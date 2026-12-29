[Documentation](README.md)

# Configuration

## Settings

Copy `.env.example` to `.env`, change what you need, then run `docker compose up -d`. The variables in the file are active and hold the default values, so the copy works as it is:

| Variable | Default | Use |
|---|---|---|
| `PORT` | `8080` | port of the app |
| `BIND` | `127.0.0.1` | address it listens on |
| `THREADS` | `4` | threads used by the models |
| `LAYOUT_MODELS` | all the [layout models](models.md#layout-models) | models that can find the boxes, separated by commas (see [Choosing the models](#choosing-the-models)) |
| `OCR_MODELS` | PP-OCRv6, PaddleOCR-VL, PP-StructureV3, Xiaomi-OCR-0, GLM-OCR, MiniCPM-OCR | models that can read the text, separated by commas |
| `FORMULA_MODELS` | all the [formula models](models.md#formula-models) | models that can read the formulas for PP-StructureV3, separated by commas |
| `DESCRIPTION_MODELS` | Qwen3-VL 2B, Qwen3-VL 4B | models that can write the descriptions, separated by commas |
| `DECISION_MODELS` | `position`, Jev-Vision 2B, Qwen3-VL 2B | models that can look for the captions, separated by commas |
| `SIMILARITY_MODELS` | `image`, `pp-ocrv6`, `minicpm-ocr-jev`, `jev-vision` | ways to check the words, separated by commas |

The server of a model is written in front of it, in the same lists: see [Where the models run](#where-the-models-run).

A variable with the same name already set in the shell wins over the `.env` file.

## Choosing the models

There are six choices for each document, each with its own variable:

| Variable | Job of the models | Entries |
|---|---|---|
| `LAYOUT_MODELS` | find the boxes | short names of the [layout models](models.md#layout-models) |
| `OCR_MODELS` | read them. With PP-OCRv6, the others can read only [tables and formulas](models.md#tables-and-formulas-by-another-model) | short names or references |
| `FORMULA_MODELS` | read the formulas, when PP-StructureV3 reads the rest | names of the [formula models](models.md#formula-models) |
| `DESCRIPTION_MODELS` | describe pictures, stamps and signatures | short names, `qwen3-vl-2b` and `qwen3-vl-4b`, or references |
| `DECISION_MODELS` | look for the [caption](descriptions.md#captions) of each picture | `position`, which needs no model, short names, `jev-vision` and `qwen3-vl-2b`, or references |
| `SIMILARITY_MODELS` | [check the words](verification.md#checking-the-words-too) of the result | short names or references |

They follow the same rules:

- The entries are separated by commas, in the order in which the interface shows them. **The first one is selected at start.**
- Without a value all the models of `.env.example` are there. Where a job can be done without downloading anything, that comes first: PP-OCRv6 to read, `position` for the captions, `image` to check. Then come those tested the most. The lists of the layout, of the formulas and of the descriptions have only models to download.
- **With a single entry the choice disappears from the interface**, which has one line less. If the only entry is in `OCR_MODELS`, the last step disappears too, because there is nothing to compare with. The model of the captions is shown only with the descriptions on, the one of the formulas only with PP-StructureV3 and the one of tables and formulas only with PP-OCRv6, because they have no other use.
- A reference is the name of a model in Docker Hub (`ai/...`) or Hugging Face (`hf.co/...`). All of them but the layout and formula models, and PP-OCRv6, can have the [server that runs them](#where-the-models-run) in front.
- An entry that cannot be used is left out, and the interface says why.
- Nothing has to be rebuilt: `docker compose up -d` is enough.

For example, one model for the boxes, two that read, one that describes, one for the captions and two ways to check the words:

```bash
LAYOUT_MODELS=pp-doclayoutv4
OCR_MODELS=paddleocr-vl,pp-structurev3
DESCRIPTION_MODELS=http://llama-cpu:8003@qwen3-vl-2b
DECISION_MODELS=hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M
SIMILARITY_MODELS=image,http://jev:8002@minicpm-ocr-jev
```

In `OCR_MODELS` each entry is one of these:

- **A short name**: `pp-ocrv6`, `paddleocr-vl`, `pp-structurev3`, `xiaomi-ocr-0`, `glm-ocr` or `minicpm-ocr`. The first one is the [classic OCR](models.md#the-classic-ocr) and runs inside the app, without a server.
- **The reference of another version of these models**, such as `hf.co/openbmb/MiniCPM-OCR-1.0-gguf:Q4_K_M`. It is recognised by the short name inside the reference and gets the same requests and the same context.
- **The reference of any other vision model** that its server can run. The server gives the name of a model but not the requests it was trained with, so the app asks with generic ones: plain text, tables in HTML, formulas in LaTeX. A model made for OCR may need its own: add it to `app/bestocr/models.yaml`, where a short name, requests, context and image size are written together, and rebuild the image.

In `SIMILARITY_MODELS` each entry is `image`, `pp-ocrv6`, `minicpm-ocr-jev`, `jev-vision`, the reference of another version of the last two, or the reference of any other decision model. `minicpm-ocr-jev` can only do this job: in the other lists it is left out.

A model that has not been downloaded yet is marked in the interface. It is [downloaded when you say so](using-the-app.md#models-to-download), and a document waits for all the models it needs.

Layout models run inside the app, which also checks that the file is the expected one. PP-StructureV3 and the formula models are downloaded by the `structure` container.

The `models` section of Docker Compose is not used, because there every model has to be written by hand in the file: a list in a variable cannot fill it.

## Where the models run

In `OCR_MODELS`, `DESCRIPTION_MODELS`, `DECISION_MODELS` and `SIMILARITY_MODELS` an entry can tell the server of the model, as `address@model`:

```bash
# Jev-Vision on Docker Model Runner, Qwen3-VL in the container "jev"
DECISION_MODELS=hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M,http://jev:8002@ai/qwen3-vl:2B-UD-Q4_K_XL
# PaddleOCR-VL on another computer with a graphics card, and here too
OCR_MODELS=https://gpu.example.com:5000@paddleocr-vl,paddleocr-vl
```

Without an address a model runs on Docker Model Runner of this computer, except those that have their own container: `pp-structurev3`, on `http://structure:8001`, `minicpm-ocr-jev`, on `http://jev:8002`, and Qwen3-VL, on [`http://llama-cpu:8003`](#the-container-llama-cpu). If the same model is on two servers, the interface adds the address to the name of the second one.

The app recognises the kind of server by itself:

| Server | Download from the interface | Context |
|---|---|---|
| Docker Model Runner, here or on another computer | yes | [set by the app](#model-context-in-dmr) |
| llama.cpp started without a model, as the containers `llama-cpu` and `jev` | yes, from Hugging Face. For the `ai/` models of the lists it takes the same files from there | the one of its command: 8192 tokens for both |
| Any other with the chat of OpenAI (`/v1/chat/completions`), such as vLLM or llama.cpp started with its model | no: start it with the model you want | the one it was started with: at least 8192 tokens, 16384 for PaddleOCR-VL |
| The `structure` service, only for `pp-structurev3` | yes, with the model of the formulas | - |

- **Name of the model**: on a server of the third kind the names are chosen by who starts it. The app looks for the one written in the list, then for a version of the same model: `paddleocr-vl` finds `PaddlePaddle/PaddleOCR-VL-1.8`. A llama.cpp server with its only model answers to any name.
- **`minicpm-ocr-jev`** needs the endpoint `/v1/systemone`, which llama.cpp has.
- **A container of `compose.yaml`** is called by the name of its service. A server on this computer but outside Docker is `http://model-runner.docker.internal:PORT`, and it has to listen on the Docker network too.
- **Privacy**: a server on another computer receives the images of the boxes, or of the whole pages in the content mode. Use `https` if the network is not yours alone. A user name and a password can be written as in any address, `https://user:password@gpu.example.com@paddleocr-vl`: they are not shown in the interface. A key of the kind "Bearer" is not supported yet.
- **Memory**: the app frees the memory of the servers on this computer. Those elsewhere manage their own, because they may be working for someone else too.

![Models on three servers. One does not answer, and the notice is about an entry that cannot be used](images/servers.png)

## The container llama-cpu

`llama-cpu` is a llama.cpp server that works on the processor only. A graphics card can be unable to run some models, for example an old Intel one whose Vulkan driver has no 16-bit storage: llama.cpp then stops with `Unsupported device`. Those models go here, and Docker Model Runner keeps the others and its settings. Qwen3-VL, which writes the descriptions, is here from the start.

- **Which models**: any of `OCR_MODELS`, `DESCRIPTION_MODELS`, `DECISION_MODELS` and `SIMILARITY_MODELS`, with `http://llama-cpu:8003@` in front of its name. The app never moves a model by itself.
- **Download**: from the interface, as for Docker Model Runner. The files come from Hugging Face.
- **Memory**: one model at a time, about 3 GB for Qwen3-VL 2B while it works. It leaves the memory after 60 seconds without requests. With `--models-max 2` in the command of the container two stay loaded together.
- **Context**: 8192 tokens for every model. To run PaddleOCR-VL here, `--ctx-size 16384` is the value of its guide.
- **Processor only**: `--device none`, in the command of the container, keeps every model away from the graphics card. The image is the one of `jev`, which can use a card through Vulkan.

For example, GLM-OCR on the processor, beside the models on Docker Model Runner:

```bash
OCR_MODELS=paddleocr-vl,http://llama-cpu:8003@glm-ocr
```

To take Qwen3-VL back to Docker Model Runner: `DESCRIPTION_MODELS=http://model-runner.docker.internal:12434@qwen3-vl-2b`. The same address works in `DECISION_MODELS`.

## Model context in DMR

DMR gives each model a context of 4096 tokens, too few for tables and dense pages. The app sets the right value by itself, right before each run, with a call to `POST /engines/_configure`:

| Model | Context | Source of the value |
|---|---|---|
| PaddleOCR-VL 1.8 | 16384 | official guide |
| MiniCPM-OCR 1.0 | 8192 | official guide |
| GLM-OCR | 8192 | our choice |
| Xiaomi-OCR-0 | 8192 | our choice: enough for the largest image of a page and 6000 tokens of text. The guide uses 16384 with vLLM |
| Jev-Vision 2B, and the other decision models | 8192 | our choice |

To change it, edit `context` in `app/bestocr/models.yaml` and rebuild the image. A larger context uses more RAM. The models of [`llama-cpu`](#the-container-llama-cpu) have the one of its command.

DMR would also keep every model in memory for five minutes after its last answer. At each run the app frees those it does not need, with `POST /engines/unload`: only the model that reads the text and the one about to work, such as the one that looks for the captions, stay. llama.cpp would also keep the images and answers already done, up to 8 GB for each model, in case they are asked again. Here every image is new, so the app sets `--cache-ram 0`.

To set it by hand, for example when using the model outside the app:

```bash
docker model configure --context-size 16384 hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF
```

If DMR refuses the automatic call, the app goes on and shows a warning with the command to use.

## DPI

The initial value is 150, and the options are 100, 150, 200, 300, 400 and 600. Higher DPI help with small print. Scans are never enlarged, so the interface only shows the options that are useful for the uploaded file:

- **PNG and JPG**: the resolution written in the file is used. If it is missing, or is a placeholder such as 72 or 96, it is estimated from the chosen sheet size.
- **Scanned PDFs**: the image inside each page is measured, and the most detailed one counts.
- **PDFs with visible text or no large image**: all options stay, because they have no resolution of their own.

A scan at 1200 or 2400 DPI is accepted, and is reduced to the chosen value while it is opened: an A4 page at 2400 DPI has 557 million pixels, and nothing in the text needs them. The higher the DPI, the slower the vision models, because they receive larger crops: PaddleOCR-VL, on four threads with the instructions of an Intel Haswell processor, took 6 s for a paragraph of five lines at 150 DPI, 18 s at 300 and 47 s at 600.

## Document language

It is chosen in the interface for each document: Italian (default) or Polish. It is passed to PP-StructureV3 and written in the DOCX, so that the spell checker uses the right language. The vision models recognise the language by themselves and have no such setting. For Italian and Polish PP-StructureV3 uses the same model for the Latin alphabet, so the reading does not change. Descriptions are always in Italian.
