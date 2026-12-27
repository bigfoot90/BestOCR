FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 HF_HUB_DISABLE_XET=1 PATH=/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3 python3-venv \
      libgl1 libglib2.0-0t64 libgomp1 \
    && python3 -m venv /venv
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
RUN useradd -m bestocr && mkdir /home/bestocr/.paddlex && chown bestocr /home/bestocr/.paddlex
USER bestocr
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8001/health',timeout=4)"
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001"]
