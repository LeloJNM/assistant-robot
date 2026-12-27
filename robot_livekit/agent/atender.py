"""Atende os robôs nas salas do LiveKit: cada aperto do botão abre uma sala nova.

    python atender.py dev      # contra o servidor LiveKit do .env

Precisa de OPCAO_DE_VOZ, LIVEKIT_URL, LIVEKIT_API_KEY e LIVEKIT_API_SECRET no .env.
Com PAINEL_URL e PAINEL_SEGREDO, manda o resumo sem dados pessoais para o server/.
"""
from __future__ import annotations

import os

from livekit.agents import AgentServer, JobContext, cli
from livekit.agents.voice.room_io import RoomOptions

from tutor import config, opcoes, robo, servicos
from tutor.resumo import LIMITE, limpar_e_enviar

TOPICO_DOS_OLHOS = "olhos"  # o mesmo nome está no firmware

config.carregar_env()  # cada conversa roda em um processo próprio, que importa este arquivo
servidor = AgentServer(shutdown_process_timeout=LIMITE + 30)


@servidor.rtc_session()
async def atender(ctx: JobContext) -> None:
    opcao = os.environ.get("OPCAO_DE_VOZ", "")
    if opcao not in config.CHAVES:
        raise SystemExit(f"OPCAO_DE_VOZ deve ser uma de: {', '.join(config.CHAVES)}")
    if faltam := servicos.chaves_faltando(opcao):
        raise SystemExit(f"Falta no .env: {', '.join(faltam)}")

    await ctx.connect()
    participante = await ctx.wait_for_participant()
    professor = servicos.professor(opcao)
    sessao, agente = opcoes.montar(opcao, professor=professor)
    robo.encerrar_no_silencio(sessao, lambda: sessao.shutdown(drain=False))
    sessao.on("close", lambda _: ctx.shutdown("fim da conversa"))
    olhos = robo.mostrar_olhos(sessao, lambda estado: ctx.room.local_participant.publish_data(
        estado, reliable=True, topic=TOPICO_DOS_OLHOS
    ))

    async def ao_terminar() -> None:
        olhos.cancel()
        painel, segredo = os.environ.get("PAINEL_URL"), os.environ.get("PAINEL_SEGREDO")
        if painel and segredo:
            await limpar_e_enviar(
                professor.perguntas(), servicos.limpador(opcao), painel, segredo, participante.identity
            )

    ctx.add_shutdown_callback(ao_terminar)
    await sessao.start(
        agente, room=ctx.room, record=False,
        room_options=RoomOptions(
            participant_identity=participante.identity,
            text_input=False, text_output=False,  # a transcrição não sai do agente
            delete_room_on_close=True,  # é assim que a placa sabe que a conversa acabou
        ),
    )


if __name__ == "__main__":
    cli.run_app(servidor)
