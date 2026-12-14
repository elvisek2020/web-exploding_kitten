FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Non-root uživatel (UID 1000)
RUN useradd -u 1000 -ms /bin/bash appuser

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Kód leží v /app/app jako balíček app (spouští se app.main:app).
# --chown: soubory musí být čitelné pro appuser bez ohledu na práva v repu
COPY --chown=appuser:appuser app /app/app

USER appuser

EXPOSE 8000

# Healthcheck přes Python - image nepotřebuje curl
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=4)" || exit 1

# Verze se mění pouze ručně v app/static/version.json (formát RRRRMMDD.HHMM)
# --proxy-headers: respektuje X-Forwarded-For za reverse proxy.
#   Kterým proxy věřit řídí env proměnná FORWARDED_ALLOW_IPS (čte ji uvicorn),
#   default "127.0.0.1" - bez nastavení se forwarded hlavičkám nevěří.
# --ws-max-size: tvrdý strop velikosti WebSocket zprávy (aplikace sama hlídá
#   MAX_WS_MESSAGE_SIZE, ale až po přečtení celé zprávy do paměti).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--ws-max-size", "16384"]
