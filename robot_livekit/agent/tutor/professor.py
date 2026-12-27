"""O que o robô deve fazer em cada turno: dica, explicação, prova oral ou recusa.

Quem conta dicas e perguntas é este código; o modelo só recebe a orientação do turno e
escreve (ou fala) a resposta. Por isso a mesma lógica serve à transcrição + texto + voz e
ao modelo único que ouve e fala.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, replace
from typing import Protocol

from .ia import IA, Mensagem, ler_json
from .moderacao import Moderador

logger = logging.getLogger("tutor")

MAXIMO_DE_DICAS = 2
TOTAL_DE_PERGUNTAS = 5
LIMITE = 8.0  # s para a moderação e a análise; depois disso, conta como falha

RECUSA = (
    "Desculpa, não posso falar sobre isso. Que tal a gente conversar sobre "
    "os seus estudos ou algum projeto da sala maker?"
)
PEDIR_PARA_REPETIR = "Desculpa, me perdi aqui. Você pode repetir, por favor?"
QUAL_TEMA = "Vamos fazer uma prova oral! Qual é o tema?"

REGRAS = (
    "\n\nA cada fala da criança você recebe uma orientação do turno. Siga a orientação "
    "e nunca fale dela."
)

_SEM_NOTA = "Não dê nota nem diga quantas ela acertou."


@dataclass(frozen=True)
class Analise:
    tipo: str  # pergunta, exercicio, tentativa, conversa, prova; na prova: resposta, duvida, parar
    acertou: bool | None = None
    tema: str = ""


TIPOS = {"pergunta", "exercicio", "tentativa", "conversa", "prova", "resposta", "duvida", "parar"}


@dataclass(frozen=True)
class Estado:
    modo: str = "livre"  # livre, exercicio, esperando_tema, prova
    dicas: int = 0
    pergunta: int = 0  # na prova, a pergunta que está em aberto
    tema: str = ""
    enunciado: str = ""

    @property
    def esperar_mais(self) -> bool:
        """Na prova a criança pensa mais antes de falar e no meio da resposta."""
        return self.modo == "prova"


@dataclass(frozen=True)
class Registro:
    """Uma pergunta da conversa. Só sai daqui depois de passar por `resumo.py`."""

    pergunta: str
    tema: str
    tipo: str  # pergunta, exercicio, prova
    travou: bool = False


@dataclass(frozen=True)
class Orientacao:
    estado: Estado
    dizer: str | None = None  # fala pronta, sem passar pelo modelo
    instrucao: str | None = None  # ou o que o modelo deve fazer neste turno
    registro: Registro | None = None
    bloqueada: bool = False
    fala: str = ""


class Analista(Protocol):
    async def analisar(
        self, fala: str, historico: list[Mensagem], modo: str
    ) -> Analise | None: ...


_PEDIDO_AO_ANALISTA = """\
Você classifica a última fala de uma criança em uma conversa com um robô tutor.
Responda só com JSON: {"tipo": "...", "acertou": true, false ou null, "tema": "assunto em até 3 palavras"}

Tipos:
- "exercicio": pede a solução de um exercício ou uma conta de lição, com resposta certa
- "pergunta": curiosidade ou dúvida simples, que se responde direto
- "tentativa": tenta resolver o exercício em aberto, diz que não sabe ou pede a resposta
- "prova": pede para ser testada com perguntas sobre um tema
- "conversa": cumprimento, agradecimento ou outra coisa
Durante uma prova oral, use só:
- "resposta": responde a pergunta da prova, mesmo dizendo que não sabe
- "duvida": pede para repetir ou explicar a pergunta
- "parar": quer encerrar a prova
"acertou" só vale para "tentativa" e "resposta"; nos outros, null.
"""


class AnalistaIA:
    def __init__(self, ia: IA) -> None:
        self._ia = ia

    async def analisar(self, fala: str, historico: list[Mensagem], modo: str) -> Analise | None:
        conversa = "\n".join(
            f"{'Criança' if m['role'] == 'user' else 'Robô'}: {m['content']}" for m in historico[-4:]
        )
        dados = ler_json(await self._ia.completar([
            {"role": "system", "content": _PEDIDO_AO_ANALISTA},
            {"role": "user", "content": (
                f"Situação: {modo}\nConversa até aqui:\n{conversa or '(começo)'}\n\nÚltima fala: {fala}"
            )},
        ]))
        if not isinstance(dados, dict) or dados.get("tipo") not in TIPOS:
            return None
        acertou, tema = dados.get("acertou"), dados.get("tema")
        return Analise(
            dados["tipo"],
            acertou if isinstance(acertou, bool) else None,
            tema.strip()[:60] if isinstance(tema, str) else "",
        )


def tema_da_prova(fala: str) -> str | None:
    """O tema pedido em "prova oral de ...", "" se faltou o tema, None se não é um pedido."""
    achado = re.search(r"\bprova oral\b(.*)", fala, re.I | re.S)
    if not achado or re.search(r"\bn[ãa]o\b.*\bprova oral\b|\bo que (é|e)\b", fala, re.I):
        return None
    tema = re.sub(r"\bpor favor\b", "", achado[1], flags=re.I)
    tema = re.sub(r"^\W*(de|do|da|dos|das|sobre|com|em)\b", "", tema, flags=re.I)
    return tema.strip(" ,.?!\n")


def _quer_parar(fala: str) -> bool:
    return bool(re.search(
        r"\b(quero|vamos|pode|podemos) (parar|terminar|encerrar)\b|\bpar[ae] a prova\b"
        r"|\bn[ãa]o quero mais\b|^\W*(chega|cansei|parar)\W*$", fala, re.I,
    ))


def _quer_repetir(fala: str) -> bool:
    return len(fala.split()) <= 8 and bool(re.search(
        r"\brepet[ei]|\brepita\b|\bn[ãa]o (entendi|escutei|ouvi)\b", fala, re.I
    ))


class Professor:
    def __init__(self, moderador: Moderador, analista: Analista, *, limite: float = LIMITE) -> None:
        self.moderador, self._analista, self._limite = moderador, analista, limite
        self._turnos: dict[int, Orientacao] = {}

    @property
    def estado(self) -> Estado:
        return self._turnos[max(self._turnos)].estado if self._turnos else Estado()

    @property
    def falas_bloqueadas(self) -> set[str]:
        """Ficam fora do histórico que vai ao modelo."""
        return {o.fala for o in self._turnos.values() if o.bloqueada}

    async def turno(
        self, fala: str, historico: list[Mensagem] = (), numero: int | None = None
    ) -> Orientacao:
        """Decide o turno `numero` (sem número, o próximo).

        Alguns fornecedores pedem a resposta antes de ter certeza do fim da fala e depois
        pedem de novo. Refazer o mesmo turno parte do estado anterior a ele: não gasta dica
        nem pergunta da prova.
        """
        numero = max(self._turnos, default=0) + 1 if numero is None else numero
        ja_feita = self._turnos.get(numero)
        if ja_feita and ja_feita.fala == fala:
            return ja_feita
        self._turnos = {n: o for n, o in self._turnos.items() if n < numero}
        estado = self.estado
        moderacao = asyncio.create_task(self._moderar(fala))
        analise = asyncio.create_task(self._analisar(fala, list(historico), estado))
        try:
            bloqueada = await moderacao
            if bloqueada is None:
                orientacao = Orientacao(estado, dizer=PEDIR_PARA_REPETIR)
            elif bloqueada:
                orientacao = Orientacao(estado, dizer=RECUSA, bloqueada=True)
            else:
                orientacao = self._decidir(fala, estado, await analise)
        finally:
            moderacao.cancel()
            analise.cancel()
        orientacao = replace(orientacao, fala=fala)
        self._turnos[numero] = orientacao
        return orientacao

    def perguntas(self) -> list[Registro]:
        """As perguntas da conversa, uma vez cada, marcando as que travaram."""
        juntas: dict[tuple[str, str], Registro] = {}
        for _, orientacao in sorted(self._turnos.items()):
            if r := orientacao.registro:
                anterior = juntas.get((r.tipo, r.pergunta))
                juntas[r.tipo, r.pergunta] = replace(
                    r, travou=r.travou or bool(anterior and anterior.travou)
                )
        return list(juntas.values())

    async def _moderar(self, fala: str) -> bool | None:
        try:
            return await asyncio.wait_for(self.moderador.bloqueia(fala), self._limite)
        except Exception as erro:
            logger.warning("moderação falhou: %s", type(erro).__name__)
            return None

    async def _analisar(self, fala: str, historico: list[Mensagem], estado: Estado) -> Analise | None:
        try:
            return await asyncio.wait_for(
                self._analista.analisar(fala, historico, estado.modo), self._limite
            )
        except Exception as erro:
            logger.warning("análise falhou: %s", type(erro).__name__)
            return None

    def _decidir(self, fala: str, estado: Estado, analise: Analise | None) -> Orientacao:
        tipo = analise.tipo if analise else None
        if estado.modo == "prova":
            return self._na_prova(fala, estado, analise)

        tema = tema_da_prova(fala)
        if tema is None and tipo == "prova":
            tema = analise.tema
        if tema is None and estado.modo == "esperando_tema":
            if _quer_parar(fala):
                return Orientacao(Estado(), instrucao="Diga que tudo bem e ofereça outra ajuda.")
            tema = (analise.tema if analise else "") or fala.strip(" .?!")
        if tema == "":
            return Orientacao(Estado("esperando_tema"), dizer=QUAL_TEMA)
        if tema:
            return Orientacao(
                Estado("prova", pergunta=1, tema=tema, enunciado=fala),
                instrucao=(
                    f"Comece uma prova oral de {tema}. Diga que são {TOTAL_DE_PERGUNTAS} perguntas, "
                    f"sem nota, e faça só a pergunta 1 de {TOTAL_DE_PERGUNTAS}. Ela deve ser curta "
                    "e dar para responder em voz alta."
                ),
                registro=Registro(fala, tema, "prova"),
            )
        return self._nas_dicas(fala, estado, analise)

    def _na_prova(self, fala: str, estado: Estado, analise: Analise | None) -> Orientacao:
        n, tipo = estado.pergunta, analise.tipo if analise else None
        resumo = (
            "feche a prova com um resumo falado, em duas ou três frases: o que ela mostrou que "
            f"sabe e o que vale revisar. {_SEM_NOTA}"
        )
        if _quer_parar(fala) or tipo == "parar":
            return Orientacao(Estado(), instrucao=f"Ela quer parar a prova. Diga que tudo bem e {resumo}")
        if _quer_repetir(fala) or tipo == "duvida":
            return Orientacao(estado, instrucao=(
                f"Repita a pergunta {n} da prova com outras palavras, sem dar a resposta."
            ))
        errou = bool(analise and analise.acertou is False)
        registro = Registro(estado.enunciado, estado.tema, "prova", errou)
        comentario = (
            f"Comente em uma ou duas frases a resposta à pergunta {n}: diga o que está certo e "
            "corrija com gentileza o que faltou."
        )
        if n >= TOTAL_DE_PERGUNTAS:
            return Orientacao(Estado(), instrucao=f"{comentario} Depois, {resumo}", registro=registro)
        return Orientacao(
            replace(estado, pergunta=n + 1),
            instrucao=(
                f"{comentario} Depois faça só a pergunta {n + 1} de {TOTAL_DE_PERGUNTAS} sobre "
                f"{estado.tema}, diferente das anteriores. {_SEM_NOTA}"
            ),
            registro=registro,
        )

    def _nas_dicas(self, fala: str, estado: Estado, analise: Analise | None) -> Orientacao:
        tipo = analise.tipo if analise else None
        tema = analise.tema if analise else ""
        if estado.modo == "exercicio" and tipo in (None, "tentativa", "resposta", "duvida"):
            return self._tentativa(fala, estado, analise)
        if tipo == "pergunta":
            return Orientacao(
                Estado(), instrucao="É uma pergunta simples: responda direto, em poucas frases.",
                registro=Registro(fala, tema, "pergunta"),
            )
        exercicio = Estado("exercicio", dicas=1, tema=tema, enunciado=fala)
        dica = f"dê a dica 1 de {MAXIMO_DE_DICAS} e peça para ela tentar. Não diga a resposta."
        if tipo == "exercicio":
            return Orientacao(
                exercicio, instrucao=f"É um exercício: {dica}",
                registro=Registro(fala, tema, "exercicio"),
            )
        if tipo is None:
            # Sem a análise não dá para saber o que é. O registro também fica de fora.
            return Orientacao(exercicio, instrucao=(
                f"Se for um exercício, {dica} Se for uma pergunta simples ou conversa, responda "
                "direto, em poucas frases."
            ))
        return Orientacao(Estado(), instrucao="Converse em poucas frases e ofereça ajuda nos estudos.")

    def _tentativa(self, fala: str, estado: Estado, analise: Analise | None) -> Orientacao:
        def registro(travou: bool) -> Registro | None:
            return Registro(estado.enunciado, estado.tema, "exercicio", travou) if estado.tema else None

        if analise and analise.acertou:
            return Orientacao(
                Estado(), instrucao="Ela acertou: comemore e diga em uma frase por que está certo.",
                registro=registro(False),
            )
        certa = "Confira a tentativa. Se estiver certa, comemore. Senão,"
        if estado.dicas < MAXIMO_DE_DICAS:
            n = estado.dicas + 1
            return Orientacao(replace(estado, dicas=n), instrucao=(
                f"{certa} dê a dica {n} de {MAXIMO_DE_DICAS}, mais direta que a anterior. "
                "Não diga a resposta."
            ))
        return Orientacao(
            Estado(),
            instrucao=f"{certa} explique a solução passo a passo, em frases curtas, e dê a resposta.",
            registro=registro(True),
        )
