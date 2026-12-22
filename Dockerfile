FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FINMATE_DB=/app/data/finmate.sqlite3 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
WORKDIR /app
RUN groupadd --system fincap && useradd --system --gid fincap --home-dir /app fincap && mkdir -p /app/data && chown fincap:fincap /app/data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=fincap:fincap app.py engine.py ensemble.py critical_agents.py v2.py agents.py market.py intelligence.py accounting.py execution.py security.py alerts.py operations.py delivery.py final_release.py recovery.py preflight.py manage.py ./
COPY --chown=fincap:fincap static ./static
USER fincap
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=3)"
CMD ["python","-m","uvicorn","app:app","--host","0.0.0.0","--port","8000","--workers","1","--no-proxy-headers"]
