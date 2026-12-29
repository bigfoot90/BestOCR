[Documentation](README.md)

# Models

| Model | Kind | Engine | Origin |
|---|---|---|---|
| PP-OCRv6 small, the classic OCR (default) | pipeline; quick reading, similarity | onnxruntime, inside the app | included in the image |
| PaddleOCR-VL 1.8 | vision | DMR | official PaddlePaddle GGUF |
| Xiaomi-OCR-0 | vision | DMR | third-party GGUF, not verified by Xiaomi |
| GLM-OCR | vision | DMR | Docker `ai/` catalog |
| MiniCPM-OCR 1.0 | vision | DMR | official OpenBMB GGUF |
| PP-StructureV3 | pipeline | `structure` container, PaddlePaddle | PaddleOCR 3.8 |
| Qwen3-VL 2B and 4B | descriptions; the 2B also captions | `llama-cpu` container, llama.cpp | third-party GGUF |
| PP-DocLayoutV4 and the other [layout models](#layout-models) | boxes | onnxruntime, inside the app | Hugging Face |
| Jev-Vision 2B | captions, similarity | DMR | third-party GGUF |
| MiniCPM-OCR Jev | similarity | `jev` container, llama.cpp | official OpenBMB GGUF |

To offer other models, or fewer, change the [lists](configuration.md#choosing-the-models).

## Vision and pipeline models

| | Vision | Pipeline |
|---|---|---|
| Boxes | from the layout model you choose | the same |
| Reads | one box at a time | the page, with the same boxes |
| Descriptions of pictures, stamps and signatures | by a separate model, if you want them | the same |

What a vision model writes is taken as it is. What it left out or added by itself is shown in **Verifica**, and where it differs from the other models in **Altri modelli**.

The descriptions come from a separate model because the vision models are made to transcribe. Asked in English to describe a photo, a stamp and a signature, they answered like this:

| | Photo of a cat | Red stamp | Signature |
|---|---|---|---|
| PaddleOCR-VL 1.8 | nothing | only its words, two letters wrong | "whm" |
| Xiaomi-OCR-0 | right | a person with a white shirt: invented | "m" |
| GLM-OCR | right | only its words, two letters wrong | "a blue underline" |
| MiniCPM-OCR 1.0 | right | right | right |

MiniCPM-OCR was the only one right on all three, but with the request in Italian that the app uses it copied the example given in it instead of describing the photo.

### The classic OCR

**PP-OCRv6 (solo testo)** (text only) is the initial choice, because it needs no download and no server. It is also the fastest. It finds and reads lines, and its reading is the one the app already makes to find the boxes, so after **Conferma e avvia OCR** there is nothing to wait for. In exchange:

- tables and formulas stay pictures, unless [another model reads them](#tables-and-formulas-by-another-model);
- the check of the [added words](verification.md#words-added-by-a-model) and the similarity by PP-OCRv6 use its own reading, so they find nothing in the texts. The comparison of the images and the JEV models still hold.

It never takes the place of another model: see [Troubleshooting](troubleshooting.md#troubleshooting).

### Tables and formulas by another model

With PP-OCRv6 the setting **Tabelle e formule** (tables and formulas) is shown. It starts from **Restano immagini**: they stay pictures. Any other model of `OCR_MODELS` can be chosen to read them, and only them: the texts keep coming from PP-OCRv6. The result carries both names, such as "PP-OCRv6 + PaddleOCR-VL 1.8".

It is made for computers without a graphics card, where a vision model takes several seconds for each box. These are the times of a page with 9 texts, a stamp, a table and a formula (`tests/samples/report.pdf`), on 4 cores with only the instructions of an old processor (Intel Haswell). PaddleOCR-VL had 8-bit weights:

| | Time to read | Table and formula |
|---|---|---|
| PP-OCRv6 | 1.5 s | pictures |
| PP-OCRv6, tables and formulas by PP-StructureV3 | 10 s | right |
| PP-OCRv6, tables and formulas by PaddleOCR-VL | 13 s | right |
| PP-StructureV3 | 9 s | right |
| PaddleOCR-VL | 44 s | right |

The models were already in memory. PP-StructureV3 takes about 17 s more the first time, to load.

- A page without tables and formulas takes the time of PP-OCRv6.
- Changing the choice and confirming again reads only tables and formulas.
- With PP-StructureV3 the [formula model](#formula-models) can be chosen too. It reads the texts almost for free, so beside PP-OCRv6 it saves time only in the pages that have no table and no formula.
- In **Altri modelli** PP-OCRv6 uses the choice of the document on screen.

### Why one box at a time

In the faithful mode the vision models read one box at a time, as in the pipelines published by their authors, because from a whole page no position, picture, stamp or signature comes back. The [content mode](using-the-app.md#the-two-modes) reads whole pages.

## Layout models

The layout model finds the boxes and their kinds. It works once for each document, before the recognition, and is the same whatever model reads the text. If you change the OCR model in the second step the boxes stay as they are, with your corrections, and the comparison uses the same ones for every model.

| Name for `LAYOUT_MODELS` | Model | Boxes found | Ink in the right box | Time | Charts and stamps | Reading order | Download |
|---|---|---|---|---|---|---|---|
| `pp-doclayoutv4` (default) | PP-DocLayoutV4 | **0.86** | **97%** | 0.8 s | yes | yes | 137 MB |
| `pp-doclayoutv3` | PP-DocLayoutV3 | 0.84 | 96% | 1.1 s | yes | yes | 131 MB |
| `pp-doclayoutv2` | PP-DocLayoutV2 | 0.84 | 95% | 0.9 s | yes | yes | 214 MB |
| `pp-doclayout-plus-l` | PP-DocLayout_plus-L | 0.82 | 94% | 0.8 s | yes | no | 130 MB |
| `doclayout-yolo` | DocLayout-YOLO | 0.82 | 94% | 0.9 s | no | no | 75 MB |
| `docling-heron` | Docling Heron | 0.81 | 96% | 0.9 s | no | no | 171 MB |
| `docling-heron-101` | Docling Heron 101 | 0.81 | 95% | 1.2 s | no | no | 307 MB |
| `docling-egret-m` | Docling Egret M | 0.79 | 94% | **0.4 s** | no | no | 79 MB |
| `tinylens-base` | Tinylens Base | 0.78 | 92% | 0.7 s | no | no | 84 MB |
| `tinylens-small` | Tinylens Small | 0.76 | 92% | **0.4 s** | no | no | 46 MB |

- **Boxes found** is the F1 score, from 0 to 1: how many of the boxes drawn by hand are found, and how many of those found are right. **Ink in the right box** is the share of the page content that ends in a box of its kind (text, table, formula or picture), however the text is divided: it is the one that matters most for not losing anything.
- They were measured with this app on 48 pages in English picked at random from [OmniDocBench](https://huggingface.co/datasets/opendatalab/OmniDocBench): books, articles, newspapers, slides, exam papers. Differences of one or two hundredths mean little on so few pages. The time is for one page on 4 cores, on another computer than yours.
- **Charts and stamps**: a model without these classes calls charts images. Stamps are recognised anyway by their shape and colour, with rules of the app, which also find the signatures: no model has a class for them.
- **Reading order**: without one from the model, the app takes it from the position of the boxes and columns.
- **Licences**: Apache 2.0, as declared by those who publish them. The file of DocLayout-YOLO also names AGPL-3.0 in its metadata: check it before distributing it.
- **Origin**: the files come from the authors, except those of DocLayout-YOLO, Heron 101 and Egret M, converted to ONNX by others.

Not in the list, among those we looked at: PP-DocLayout-M and S are faster, but on the same pages about a quarter of the content ended in no box or in one of the wrong kind; Surya has weights for non-commercial use only; docforensics-layout, which has a class for signatures, is AGPL-3.0 or commercial. To add one, see the comments in `app/bestocr/models.yaml`.

Formulas are located by all of them, and the chosen OCR model transcribes them to LaTeX. If the transcription fails or is incomplete, the formula stays in the document as an image. PP-StructureV3 uses the same boxes and reads formulas too, because here it runs on the PaddlePaddle engine: its documentation asks to disable them only with the onnxruntime engine.

## Formula models

PP-StructureV3 is a chain of small models, and the one for the formulas can be chosen, in **Modello delle formule**. It is shown when PP-StructureV3 is the model that reads, or the one that reads tables and formulas beside PP-OCRv6. The vision models read the formulas by themselves.

| Name for `FORMULA_MODELS` | Model | Formulas right | Time for each formula | Download |
|---|---|---|---|---|
| `pp-formulanet-s` (default) | PP-FormulaNet-S | **11 of 12** | **0.7 s** | 230 MB |
| `pp-formulanet-plus-s` | PP-FormulaNet_plus-S | 9 of 12 | 1.2 s | 250 MB |
| `pp-formulanet-plus-m` | PP-FormulaNet_plus-M | 10 of 12 | 1.9 s | 600 MB |
| `pp-formulanet-plus-l` | PP-FormulaNet_plus-L | 10 of 12 | 8.5 s | 700 MB |
| `pp-formulanet-l` | PP-FormulaNet-L | **11 of 12** | 8.0 s | 700 MB |
| `unimernet` | UniMERNet | **11 of 12** | 3.4 s | 1.6 GB |

- They read one page with 12 formulas set in type (fractions, sums, an integral, a matrix, a system), on 4 cores. It is a small trial, and one formula more or less says little: try them on yours.
- Most of the errors are small: a comma or a dot that is not there, a missing bracket. PP-FormulaNet_plus-S only added a comma, a full stop or a brace in three formulas; UniMERNet lost the shape of the matrix.
- In the three-page document of the screenshots PP-FormulaNet_plus-S takes the index *i* of a sum for a *j*; PP-FormulaNet-S reads it right.
- Changing the model loads PP-StructureV3 again, about half a minute.
- The memory is about the same with all of them: the `structure` container takes 3 to 5 GB of RAM while it reads that page, and about 2.5 GB when it has finished (3.7 GB with UniMERNet).
- LaTeX_OCR_rec, the last one that PaddleOCR has, is not in the list because it stops with an error on this version of PaddlePaddle.

Changing it and confirming again reads only the formulas. In **Altri modelli** PP-StructureV3 uses the one chosen last, or the first of the list.

## Decision models and Docker Model Runner

llama.cpp serves decision models on a dedicated endpoint, `/v1/systemone`. DMR does not forward it: version 1.2.11 answers 404, and the route is not in the code as of 23 December 2026. For this reason the app queries Jev-Vision through the chat endpoint and reads the probability of each answer. MiniCPM-OCR Jev works only with that endpoint, so it runs outside DMR, in the container `jev` (see [The two JEV models](verification.md#the-two-jev-models)).

The same container can run Jev-Vision as well, so that both decision models are out of DMR:

```
DECISION_MODELS=http://jev:8002@hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M
SIMILARITY_MODELS=image,http://jev:8002@minicpm-ocr-jev
```

- They take turns: about 3.3 GB of RAM, whichever is working. The app uses them in two different moments, for the captions and for the check, so each is loaded once, in about 5 seconds.
- With `--models-max 2` in the command of the container they stay loaded together: 6.4 GB. It only saves those seconds.
- The answers are as good as with DMR, no better. Asked through `/v1/systemone`, with a file made for it (`nikolaus714/Jev-Vision-2B-GGUF`), Jev-Vision found 49 captions out of 52, and 50 through the chat. On altered texts it found 30 of 42 through that endpoint, against the 41 of MiniCPM-OCR Jev. So the app goes on asking it through the chat, and DMR stays the default.

To follow:

- [docker/model-runner #1076, *Decision Models Support*](https://github.com/docker/model-runner/issues/1076): the request for DMR. It was closed as completed on 1 October 2026, but with no linked PR and without the endpoint in the code.
- [ggml-org/llama.cpp #29818](https://github.com/ggml-org/llama.cpp/pull/29818): the PR that brought the endpoint to llama.cpp, merged on 2 October 2026.

To check whether it has arrived after a DMR update: `curl -i -X POST http://localhost:12434/engines/llama.cpp/v1/systemone`. As long as it answers 404, it is not there.
