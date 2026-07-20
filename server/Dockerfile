# Imagem do servidor Robot Tutor (FastAPI/Uvicorn) para deploy em container
# (Fly.io, ou qualquer host que rode Docker — ex.: VM Oracle Always Free).
#
# Python 3.13-slim: o README pede 3.14, mas numpy==2.5.1 e scipy==1.18.0 têm
# wheels prontos para 3.13 (evita compilar scipy do zero, o que exigiria
# BLAS/Fortran e falharia no slim). Nada no código exige 3.14 especificamente.
FROM python:3.13-slim

WORKDIR /app

# Dependências primeiro, para aproveitar o cache de camada quando só o código muda.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copia o pacote da aplicação para /app/app → `app.main:app` e o static_dir
# (server/app/static → /app/app/static) resolvem sem mudar nada no código.
COPY app/ ./app/

# O SQLite mora no volume persistente montado em /data (ver fly.toml). Sobrescreve
# o default do pacote (server/data/devices.db) para o banco sobreviver a deploys.
ENV DEVICE_STORE_PATH=/data/devices.db

EXPOSE 8000

# host/port são configuráveis por env (Settings), mas fixamos aqui o bind público
# do container. --host 0.0.0.0 é obrigatório para o Fly alcançar o processo.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
