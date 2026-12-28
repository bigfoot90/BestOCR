FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 HF_HUB_DISABLE_XET=1 PATH=/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3 python3-venv \
      libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /venv
WORKDIR /srv
COPY requirements.txt .
# PaddleX looks for the package opencv-contrib-python, which brings Qt and needs OpenGL: the build without windows is put over it.
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --no-deps opencv-contrib-python-headless==4.10.0.84 \
    && rm -r /venv/lib/python3*/site-packages/opencv_contrib_python.libs
COPY server.py .
RUN useradd -m bestocr && mkdir /home/bestocr/.paddlex && chown bestocr /home/bestocr/.paddlex
USER bestocr
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8001/health',timeout=4)"
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001"]
