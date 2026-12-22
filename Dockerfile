FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# El estado vive en un volumen: la simulación se puede parar y reanudar
ENV DARWIN_DATA=/estado/cache DARWIN_MEMORY=/estado/memory PYTHONUNBUFFERED=1
RUN useradd --create-home darwin && mkdir /estado && chown darwin /estado
USER darwin
VOLUME /estado
CMD ["python", "run_forever.py"]
