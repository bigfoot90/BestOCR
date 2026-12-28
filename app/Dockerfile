FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PATH=/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3 python3-venv \
      libreoffice-writer-nogui libreoffice-math-nogui pandoc fonts-liberation fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /venv
WORKDIR /srv
COPY requirements.txt .
# rapidocr asks for opencv-python, which brings Qt and needs OpenGL: the build without windows takes its place.
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y opencv-python opencv-python-headless \
    && pip install --no-cache-dir --no-deps $(grep opencv requirements.txt)
COPY bestocr bestocr
COPY static static
RUN useradd -m bestocr && mkdir /data && chown bestocr /data
USER bestocr
ENV DATA=/data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8000/health',timeout=4)"
CMD ["uvicorn", "bestocr.main:app", "--host", "0.0.0.0", "--port", "8000"]
