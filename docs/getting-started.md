[Documentation](README.md)

# Getting started

## What you need

- Linux with Docker Engine and its Compose plugin. The app was built for a computer with 4 cores, 20 GB of RAM and no graphics card.
- About 20 GB of free disk space for images and models.
- Docker Model Runner (DMR), which runs the models. On Ubuntu and Debian:

```bash
sudo apt-get update && sudo apt-get install docker-model-plugin
docker model version
```

## Install

From the project folder:

```bash
docker compose up -d --build
docker model pull hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF
# Only for the content mode:
docker model pull hf.co/prithivMLmods/Xiaomi-OCR-0-GGUF:Q6_K
# Only for the descriptions:
docker model pull hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M
```

On first use the app downloads the layout model (about 135 MB) and the `structure` container downloads the PP-StructureV3 models. The `llama-cpu` container downloads the model of the descriptions, 1.95 GB, when you press its button in the interface. The `jev` container downloads its model only if you [ask for it](verification.md#the-two-jev-models). Both use the image of Docker Model Runner, 355 MB if it is not on the computer yet. After that the network is no longer needed. Documents never leave the computer, unless you write [the address of another one](configuration.md#where-the-models-run) before a model, and the usage statistics that onnxruntime sends to Microsoft by default are turned off.

## Read a document

1. Open <http://localhost:8080>.

   ![Start: settings on the left, area for the document on the right](images/start.png)

2. Choose the settings, or leave the initial ones, and drop a PNG, JPG or PDF file. Models marked **(da scaricare)**, to be downloaded, have a button under the settings.
3. The pages are straightened and their boxes appear. Correct them if needed, then press **Conferma e avvia OCR** (confirm and start).
4. When the last page is ready, download the document with the button at the top right. Check it in **Verifica** first.

[Using the app](using-the-app.md) explains every step.

## Access from the network

The app only answers to the computer it runs on. To open it from another computer on the network, copy `.env.example` to `.env`, set `BIND=0.0.0.0` and restart. The app has no password: whoever reaches the port sees every document.

## Update

```bash
docker compose up -d --build
```

Documents and downloaded models stay in their Docker volumes. When the names of the variables change, compare your `.env` with the new `.env.example`.
