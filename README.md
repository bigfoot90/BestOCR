# BestOCR

Local web application that turns PNG, JPG and PDF scans without text into editable documents. It runs on CPU, in Docker containers, with the models served by Docker Model Runner (DMR) or by [another server](#where-the-models-run).

The interface is in Italian for now. All its texts are in one file, so [translations](#contributing) are easy to add.

## Getting started

You need Docker Engine with the Compose plugin, about 20 GB of free disk space and the Model Runner plugin. On Ubuntu and Debian:

```bash
sudo apt-get update && sudo apt-get install docker-model-plugin
docker model version
```

From the project folder:

```bash
docker compose up -d --build
docker model pull hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF
# Only for the content mode:
docker model pull hf.co/prithivMLmods/Xiaomi-OCR-0-GGUF:Q6_K
# Only for the descriptions:
docker model pull ai/qwen3-vl:2B-UD-Q4_K_XL
docker model pull hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M
```

Open <http://localhost:8080>, choose the settings and drop a document: the pages are prepared at once, then you check the boxes and start the recognition. Models can also be downloaded from the interface.

On first use the app downloads the layout model (about 135 MB) and the `structure` container downloads the PP-StructureV3 models. The `jev` container uses the image of Docker Model Runner, 355 MB if it is not on the computer yet, and downloads its model only if you [ask for it](#the-two-jev-models). After that the network is no longer needed. Documents never leave the computer, unless you write [the address of another one](#where-the-models-run) before a model, and the usage statistics that onnxruntime sends to Microsoft by default are turned off.

The app only answers to the computer it runs on. To open it from another computer on the network, copy `.env.example` to `.env`, set `BIND=0.0.0.0` and restart. The app has no password: whoever reaches the port sees every document.

## The two modes

The first setting says what you need from the document:

| | **Fedele** (faithful) | **Contenuto** (content) |
|---|---|---|
| For | documents whose form matters as much as the words: contracts, forms, deeds | text for a language model, a search engine or notes |
| The model reads | one box at a time | the whole page in one request, and decides order, headings and tables by itself |
| Steps | the five [below](#the-steps) | Documento and Risultato: nothing to confirm |
| Headers, footers, page numbers | kept | left out |
| Pictures, stamps, signatures | kept as images, in their place | a description where the picture was, if you want it |
| Charts | kept as images | a description and a table with their data |
| Download | DOCX, DOC, PDF, Markdown | Markdown |

**Passa a Fedele** (go to Faithful), at the top right of a result, opens the boxes of the same document, already found: confirm them to have the faithful version. Both results are kept: the mode in the settings goes from one to the other, and nothing already read is read again.

How the content mode works:

1. The pages are prepared and their boxes found as in the faithful mode, in a few seconds per page. Here the boxes only tell where the pictures are and which lines are headers and footers.
2. Each page is sent to the model with the request published by its authors. The answer becomes Markdown: tables as Markdown tables, or HTML when they have merged cells, and formulas in LaTeX.
3. With **Descrivi gli elementi grafici**, the model of the descriptions writes a sentence for every picture, also for those with a caption, because who has only the text cannot see them. For a chart the reading model adds a table with its data. Both are a quote (`>`) after the caption, or where the picture was. The pictures have a coloured box on the original, so that you can also [choose which ones to describe](#descriptions-when-you-want-them).
4. The Markdown is compared with the quick reading of PP-OCRv6 made to find the boxes. Pages with large differences are reported.

The model is **Xiaomi-OCR-0**, so there is nothing to choose: of the four vision models it is the only one made for this too. The authors of the others describe pipelines with boxes, and on whole pages they lose the structure:

| | Pages | Words found | Headings marked | Tables | Seconds per page |
|---|---|---|---|---|---|
| Xiaomi-OCR-0 | 7 | 98% | yes | rows and cells right in all | 53-156 |
| MiniCPM-OCR 1.0 | 7 | 97% | no | right in one page of five, plain lines in the others | 69-102 |
| GLM-OCR | 4 | 96% | no | lines without cells, partly right in one page of four | 68-110 |
| PaddleOCR-VL 1.8 | 4 | 89%: it got stuck on the page in Polish | no | a list of cells | 64-123 |

Reading a page whole is not faster than reading its boxes. With Xiaomi-OCR-0 on the same seven pages:

| | Words found | Seconds per page, mean | Memory of Model Runner |
|---|---|---|---|
| Whole page | 98.2% | 82 | 2.5 GB |
| Boxes | 98.4% | 73 | 2.7 GB |

What you save is the work on the boxes, and the text does not depend on them. Compared with PaddleOCR-VL, the initial choice of the faithful mode, it is faster: 72 seconds against 98 on the four pages read by both. The pages were three in Italian, one in Polish and three in English from OmniDocBench, on 4 cores. Letters in small print need the page at 1.6 megapixels: at 1.0 it was about 10 seconds faster, but in Polish the words found fell from 97% to 90%.

**Data of the charts**: the reading model copies the numbers printed on a chart. Where there are none it estimates them from bars and lines, and a note under the table says so. On four charts, a pie and grouped bars with printed values were exact, bars without values were 1-4% off, and a chart with two lines close to each other had several wrong values.

A model of `OCR_MODELS` is offered in this mode if it has a `page` request in `app/bestocr/models.yaml`. If no model of the list has one, the choice between the two modes disappears.

## The steps

This is the faithful mode. Finding the boxes and reading them are two separate jobs. The bar above the document shows where you are; you can go back at any time.

1. **Documento** (document): choose the model that reads, the one that finds the boxes, sheet size, language and DPI, then drop the file. Here you also choose whether to describe pictures, stamps and signatures, and the models that write the descriptions, look for the captions and check the words (see [Choosing the models](#choosing-the-models)): you can change your mind later.
2. **Riquadri** (boxes): the server turns, trims and straightens every page and finds its boxes, with a progress bar. Each page can be corrected as soon as it is ready. **Conferma e avvia OCR**, at the top right, starts the recognition of all of them.
3. **Risultato** (result): the rebuilt document, next to the original. Pages appear as they are read. When the last one is ready the document can be downloaded, without waiting for the descriptions: those arrive later, one by one, and can be [asked for or taken off](#descriptions-when-you-want-them) at any time.
4. **Verifica** (check): what is missing or in excess compared with the original, and a value for each page (see [Verification](#verification)). Every piece has a button that goes back to its box, or adds one where there was none. **Modello di similarità** (similarity model), in the settings, [checks the words too](#checking-the-words-too).
5. **Altri modelli** (other models), optional: other models read the same boxes. The versions are side by side and the words that do not match in all of them are highlighted, then listed next to the crop of the original. **Usa questo risultato** makes one of them the result of the document.

The value of the whole document, the mean of its pages, is always visible at the top right.

After a correction to the boxes, the result says that it is out of date. Confirming again reads only the boxes that changed: the others, and their descriptions, are reused. If you put the boxes back as they were, the previous result is valid again.

### Correcting the boxes

- **Move and resize**: drag a box, or one of its handles. The arrow keys move it by one pixel, with Shift by ten.
- **Add**: drag on an empty area. To draw over another box, press **Aggiungi riquadro** or N first, or hold Shift.
- **Change type or delete**: use the bar beside the selected box, the right click, or Del.
- **Undo and redo**: Ctrl+Z and Ctrl+Shift+Z. The page of the change comes back on screen.
- **Turn the page**, or go back to the uncut scan, if the automatic preparation was wrong. It works on the page whose number is in the toolbar, and its boxes are searched again.

On a touch screen the first touch selects a box and the next one drags it, so that the page can still be scrolled.

What is in no box does not reach the result: that is how to leave something out, for example a coffee stain.

## Interface

The document takes all the space left by thin bars, and the window itself never scrolls.

- **One document at a time**: **Nuova scansione** (new scan) goes back to the start, after asking if something is still running. Reloading the page returns to the document on screen.
- **Settings and metrics** are in a panel on the left, opened and closed with **Impostazioni** at the bottom left. Sheet, layout, language and DPI can be changed in the first step, the OCR model also in the second, the descriptions, their models and the similarity model always: with a result on screen they act on it, and its text is not read again. Each result keeps the models it was made with, and the settings show them when you open it. A choice with a single entry is not shown. It starts open from 1200 px wide and closed below. From 900 px it sits beside the document and your choice is remembered; below, it opens over the document.
- **Pages** are one below the other, as in a word processor: at the end of one, the next begins. The page number in the toolbar follows, and pressing it lists all the pages.
- **The minimap** on the right shows every page in small, in all the steps after the first, with its boxes in their colours and its value. A light grey layer covers the part of the sheet that is on screen. In the check and in the comparison the other boxes fade, and a thick red frame marks what to look into: missing or repeated pieces, and boxes that the models read differently. The same frame is on the sheets. The whole column is a scrollbar: click where you want to go, or drag. It is narrower below 900 px and leaves its place to the document below 480 px.
- **Side by side**, every block of the result is at the height it has in the original, and the two pages scroll together.
- **Boxes** have a colour for each kind of content: titles, columns, text, tables, images, charts, captions, formulas, signatures and stamps, headers and footers, page numbers. The legend under the document shows and hides them.
- **On small windows** only the current step keeps its name, and tools that do not fit in the toolbar move to the **⋮** menu.
- **Right click** on a box to copy its text, save its crop, see its details or filter by type, and on a picture of the result also to have it described. Right click elsewhere on the page for zoom, pages, boxes and downloads. Shift + right click, or a text selection, keeps the browser menu.
- **Keyboard**: ← and → change page, ↑, ↓, Page Up, Page Down, Home and End scroll, + and − zoom, 0 returns to automatic zoom, Esc closes. Ctrl + wheel zooms too.

## Models

| Model | Kind | Engine | Origin |
|---|---|---|---|
| PaddleOCR-VL 1.8 (default) | vision | DMR | official PaddlePaddle GGUF |
| Xiaomi-OCR-0 | vision | DMR | third-party GGUF, not verified by Xiaomi |
| GLM-OCR | vision | DMR | Docker `ai/` catalog |
| MiniCPM-OCR 1.0 | vision | DMR | official OpenBMB GGUF |
| PP-StructureV3 | pipeline | `structure` container, PaddlePaddle | PaddleOCR 3.8 |
| Qwen3-VL 2B and 4B | descriptions; the 2B also captions | DMR | Docker `ai/` catalog |
| PP-DocLayoutV4 and the other [layout models](#layout-models) | boxes | onnxruntime, inside the app | Hugging Face |
| Jev-Vision 2B | captions, similarity | DMR | third-party GGUF |
| MiniCPM-OCR Jev | similarity | `jev` container, llama.cpp | official OpenBMB GGUF |
| PP-OCRv6 small | quick reading, similarity | onnxruntime, inside the app | included in the image |

The lists below replace them.

### Choosing the models

There are five choices for each document, each with its own variable:

| Variable | Job of the models | Entries |
|---|---|---|
| `LAYOUT_MODELS` | find the boxes | short names of the [layout models](#layout-models) |
| `OCR_MODELS` | read them | short names or references |
| `DESCRIPTION_MODELS` | describe pictures, stamps and signatures | short names, `qwen3-vl-2b` and `qwen3-vl-4b`, or references |
| `DECISION_MODELS` | look for the [caption](#captions) of each picture | short names, `jev-vision` and `qwen3-vl-2b`, or references |
| `SIMILARITY_MODELS` | [check the words](#checking-the-words-too) of the result | short names or references |

They follow the same rules:

- The entries are separated by commas, in the order in which the interface shows them. **The first one is selected at start.**
- Without a value all the models of `.env.example` are there, starting from those tested the most.
- **With a single entry the choice disappears from the interface**, which has one line less. If the only entry is in `OCR_MODELS`, the last step disappears too, because there is nothing to compare with. The model of the captions is shown only with the descriptions on, because it has no other use.
- A reference is the name of a model in Docker Hub (`ai/...`) or Hugging Face (`hf.co/...`). All of them but the layout models can have the [server that runs them](#where-the-models-run) in front.
- An entry that cannot be used is left out, and the interface says why.
- Nothing has to be rebuilt: `docker compose up -d` is enough.

For example, one model for the boxes, two that read, one that describes, one for the captions and two ways to check the words:

```bash
LAYOUT_MODELS=pp-doclayoutv4
OCR_MODELS=paddleocr-vl,pp-structurev3
DESCRIPTION_MODELS=ai/qwen3-vl:2B-UD-Q4_K_XL
DECISION_MODELS=hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M
SIMILARITY_MODELS=image,http://jev:8002@minicpm-ocr-jev
```

In `OCR_MODELS` each entry is one of these:

- **A short name**: `paddleocr-vl`, `pp-structurev3`, `xiaomi-ocr-0`, `glm-ocr` or `minicpm-ocr`.
- **The reference of another version of these models**, such as `hf.co/openbmb/MiniCPM-OCR-1.0-gguf:Q4_K_M`. It is recognised by the short name inside the reference and gets the same requests and the same context.
- **The reference of any other vision model** that its server can run. The server gives the name of a model but not the requests it was trained with, so the app asks with generic ones: plain text, tables in HTML, formulas in LaTeX. A model made for OCR may need its own: add it to `app/bestocr/models.yaml`, where a short name, requests, context and image size are written together, and rebuild the image.

In `SIMILARITY_MODELS` each entry is `image`, `pp-ocrv6`, `minicpm-ocr-jev`, `jev-vision`, the reference of another version of the last two, or the reference of any other decision model. `minicpm-ocr-jev` can only do this job: in the other lists it is left out.

A model that has not been downloaded yet is marked in the interface, with a button to download it.

Layout models run inside the app, which downloads the chosen one by itself the first time it is used, and checks that the file is the expected one.

The `models` section of Docker Compose is not used, because there every model has to be written by hand in the file: a list in a variable cannot fill it.

### Where the models run

In `OCR_MODELS`, `DESCRIPTION_MODELS`, `DECISION_MODELS` and `SIMILARITY_MODELS` an entry can tell the server of the model, as `address@model`:

```bash
# Jev-Vision on Docker Model Runner, Qwen3-VL in the container "jev"
DECISION_MODELS=hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M,http://jev:8002@ai/qwen3-vl:2B-UD-Q4_K_XL
# PaddleOCR-VL on another computer with a graphics card, and here too
OCR_MODELS=https://gpu.example.com:5000@paddleocr-vl,paddleocr-vl
```

Without an address a model runs on Docker Model Runner of this computer, except the two that it cannot run: `pp-structurev3`, on `http://structure:8001`, and `minicpm-ocr-jev`, on `http://jev:8002`. If the same model is on two servers, the interface adds the address to the name of the second one.

The app recognises the kind of server by itself:

| Server | Download from the interface | Context |
|---|---|---|
| Docker Model Runner, here or on another computer | yes | [set by the app](#model-context-in-dmr) |
| llama.cpp started without a model, as the container `jev` | yes, from Hugging Face. For the `ai/` models of the lists it takes the same files from there | the one of its command: 8192 tokens for `jev` |
| Any other with the chat of OpenAI (`/v1/chat/completions`), such as vLLM or llama.cpp started with its model | no: start it with the model you want | the one it was started with: at least 8192 tokens, 16384 for PaddleOCR-VL |
| The `structure` service, only for `pp-structurev3` | not needed | - |

- **Name of the model**: on a server of the third kind the names are chosen by who starts it. The app looks for the one written in the list, then for a version of the same model: `paddleocr-vl` finds `PaddlePaddle/PaddleOCR-VL-1.8`. A llama.cpp server with its only model answers to any name.
- **`minicpm-ocr-jev`** needs the endpoint `/v1/systemone`, which llama.cpp has.
- **A container of `compose.yaml`** is called by the name of its service. A server on this computer but outside Docker is `http://model-runner.docker.internal:PORT`, and it has to listen on the Docker network too.
- **Privacy**: a server on another computer receives the images of the boxes, or of the whole pages in the content mode. Use `https` if the network is not yours alone. A user name and a password can be written as in any address, `https://user:password@gpu.example.com@paddleocr-vl`: they are not shown in the interface. A key of the kind "Bearer" is not supported yet.
- **Memory**: the app frees the memory of the servers on this computer. Those elsewhere manage their own, because they may be working for someone else too.

### Vision and pipeline models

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

In the faithful mode they read one box at a time, as in the pipelines published by their authors, because from a whole page no position, picture, stamp or signature comes back. The [content mode](#the-two-modes) reads whole pages.

## How it works

In the faithful mode:

1. The page is converted to an image at the chosen DPI and put on the sheet (see [Page preparation](#page-preparation)).
2. PP-DocLayoutV4, or the layout model you chose (see [Layout models](#layout-models)), on onnxruntime, finds titles, text, tables, images, charts, formulas and stamps. If it cannot be downloaded, a less accurate fallback model included in the image is used, and the app says so.
3. PP-OCRv6 small, on onnxruntime, measures lines and font sizes. Lines that no box contains get their own box.
4. You check the boxes and confirm them. From here on their position and type do not change, whatever model reads them.
5. Each box is cropped and sent to the chosen model with the official prompt for its type. PP-StructureV3 receives the page together with the boxes, and its own layout model is not used. If a model fails on a text, the block uses the reading of PP-OCRv6 and declares it. Charts stay pictures: some models can turn them into a table, but its numbers would be guessed from the bars. A box with nothing but paper is not sent, because a model can write something even about that.
6. The formatting inside the text is measured on the scan, because the models return only the words (see [Formatting](#formatting)). The document can now be downloaded.
7. The rebuilt page is compared with the original (see [Verification](#verification)).
8. If requested, Qwen3-VL or the model you chose describes images, charts, signatures and stamps. Formulas and tables are described only if their transcription failed or is incomplete, because otherwise their content is already in the document. Images and charts that already have their own caption are skipped (see [Captions](#captions)). The same model describes them whatever model reads the text, so a picture has the same description in every version of the document. Only a formula or a table that one model could not read has a description just there.

Descriptions come last because they can take long. Where one is on its way there is a loader, replaced when the text arrives. A file downloaded meanwhile holds the descriptions ready at that moment. Stopping during the last two points keeps the document.

So onnxruntime and OpenCV work around the OCR models, not in their place.

## Page preparation

- **Trimming**: if the scan also shows what is around the sheet, such as the dark bed of the scanner, the sheet is cut out. If its outline is not clear nothing is cut.
- **Orientation**: pages turned by 90, 180 or 270 degrees are put upright, by reading a few lines in both directions. A page with almost no text stays as it is.
- **Deskewing**: small tilts are corrected.
- **Sheet size**: A4 (default), A3, A5, Letter, Legal or any size in millimetres. It gives the downloaded document its page size, and the scale of the fonts when the file does not say its resolution. Portrait or landscape is recognised by itself. If the page has other proportions, the missing part is filled with the colour of the paper.

The page is prepared once, and every following step uses the same image.

## Formatting

The words come from the chosen model; how they look is measured on the page, so it does not change with the model.

- **Bold and italic** are decided word by word, comparing stroke width and slant with the same word set in type.
- **Paragraphs**: a line ends a paragraph if the first word of the next one would have fitted on it. Alignment (left, centred, right, justified) and indents come from the position of the lines.
- **Lists**: bullets, numbers, letters and Roman numerals, with their levels. In Word they are native lists: adding an item renumbers the others. Markdown only has bullets and numbers, so letters and Roman numerals are written after a bullet.
- **Tables and formulas**: the text of a table has the size measured on the scan. Formulas take the usual size of the text in the page, so one that was larger in the original comes out smaller; in PDF and DOC there is one size for all the formulas of the document.

Underlined and struck-through text is not recognised, nor is bold inside table cells. At 100 DPI strokes are about one pixel wide: grey or coloured bold text can come out regular.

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

## Captions

Before describing an image or a chart, the app looks for its caption among the text boxes:

1. A position rule solves the obvious cases: a box classified as a caption, or a label such as "Figure 1", close and aligned.
2. In the other cases a decision model decides, **Jev-Vision 2B** unless you choose another one in **Modello decisionale** (decision model). It sees the figure and the nearby texts, numbered, and says which one is the caption, or none. It takes about 4 seconds per figure on 4 cores.

If there is a caption, no description is generated. A bare label such as "Figure 1" is not enough. The chosen box and the confidence of the model are shown in the details of the figure.

With a result on screen, another decision model looks for the captions again: pictures that turn out to have one lose their description, and the others get it. The answers of each model are kept, so going back is immediate.

If the model has not been downloaded only the rule is used, and the app says so. The licence of Jev-Vision is stated as "mixed-source-research": the authors release it for research and ask users to check the terms before any commercial use. The alternative in the list, Qwen3-VL 2B, is under Apache 2.0 and already downloaded for the descriptions, but less accurate: on a trial page it also took a sentence beside a chart for its caption.

### Decision models and Docker Model Runner

llama.cpp serves decision models on a dedicated endpoint, `/v1/systemone`. DMR does not forward it: version 1.2.11 answers 404, and the route is not in the code as of 23 December 2026. For this reason the app queries Jev-Vision through the chat endpoint and reads the probability of each answer. MiniCPM-OCR Jev works only with that endpoint, so it runs outside DMR, in the container `jev` (see [The two JEV models](#the-two-jev-models)).

To follow:

- [docker/model-runner #1076, *Decision Models Support*](https://github.com/docker/model-runner/issues/1076): the request for DMR. It was closed as completed on 1 October 2026, but with no linked PR and without the endpoint in the code.
- [ggml-org/llama.cpp #29818](https://github.com/ggml-org/llama.cpp/pull/29818): the PR that brought the endpoint to llama.cpp, merged on 2 October 2026.

To check whether it has arrived after a DMR update: `curl -i -X POST http://localhost:12434/engines/llama.cpp/v1/systemone`. As long as it answers 404, it is not there.

## Descriptions when you want them

The document does not have to be read again to add or remove descriptions. With a result on screen, in both modes:

- **Descrivi gli elementi grafici**, in the settings or in the right click on the page, works at once. Switched on, it describes the pictures that need it, following the rules above. Switched off, it takes off the descriptions it has added.
- **Right click on a picture** has **Genera la descrizione** (describe) and **Togli la descrizione** (take off), for that picture only. To do it for several, add them to the selection with Ctrl + click (⌘ on a Mac) or from the menu, then right click on one of them. The box can be clicked on the original or on the result.
- What you ask for in this way does not depend on the option: a picture is described even if it has a caption of its own, and the description stays when the option is switched off. A picture whose description you took off stays without it until the option is switched off and on again.
- **Modello delle descrizioni** (model of the descriptions): with the option on, choosing another one has them all written again.

Every description written is kept with the document, even when it is not shown, so putting it back is immediate and choosing the first model again costs nothing. The other versions of the comparison always follow. Downloads hold what is on screen at that moment, and the fidelity does not change, because the check leaves the descriptions out.

While the descriptions are being written you can ask for others or take some off: those asked for one by one go first. After a stop, or if a model fails, the notice above the document has a button for the missing ones.

The API has the same two operations: `PUT /api/runs/{id}/descriptions` with `{"descriptions": true}` and, if they change, `descriptor` and `decider`, and `POST /api/runs/{id}/pictures` with `{"ids": ["p1b5"], "describe": true}`.

## Model context in DMR

DMR gives each model a context of 4096 tokens, too few for tables and dense pages. The app sets the right value by itself, right before each run, with a call to `POST /engines/_configure`:

| Model | Context | Source of the value |
|---|---|---|
| PaddleOCR-VL 1.8 | 16384 | official guide |
| MiniCPM-OCR 1.0 | 8192 | official guide |
| GLM-OCR | 8192 | our choice |
| Xiaomi-OCR-0 | 8192 | our choice: enough for the largest image of a page and 6000 tokens of text. The guide uses 16384 with vLLM |
| Qwen3-VL 2B | 8192 | our choice |
| Jev-Vision 2B, and the other decision models | 8192 | our choice |

To change it, edit `context` in `app/bestocr/models.yaml` and rebuild the image. A larger context uses more RAM.

DMR would also keep every model in memory for five minutes after its last answer. At each run the app frees those it does not need, with `POST /engines/unload`: only the model that reads the text and the one about to work, such as the one that describes the pictures, stay. llama.cpp would also keep the images and answers already done, up to 8 GB for each model, in case they are asked again. Here every image is new, so the app sets `--cache-ram 0`.

To set it by hand, for example when using the model outside the app:

```bash
docker model configure --context-size 16384 hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF
```

If DMR refuses the automatic call, the app goes on and shows a warning with the command to use.

## Verification

The main risk is losing a piece of the document. When it is rebuilt the app compares two images of the whole page: the deskewed original and the rebuilt page, rendered as in the PDF you download. Nothing is read again.

1. Descriptions are removed from the compared copy, because they are not in the original. They stay in the downloaded files.
2. Outside the boxes, any group of ink in the original is a missing piece. Specks, lone lines and page frames are ignored.
3. For each box, the amount of ink in the original is compared with the ink of the same block in the rebuilt page. Position does not matter, because a paragraph may wrap differently.
4. A text with much more ink than the original, or a box inside another one, whose content would appear twice, is a piece in excess.
5. Words that a model wrote on its own are pieces in excess too (see [Words added by a model](#words-added-by-a-model)).

The **Verifica** step shows these pieces, cut out and numbered on the original, then the two pages side by side or overlaid. The type buttons leave some boxes out: after choosing, press **Ricalcola con questi riquadri** (recompute).

- **Fidelity**: content found × similar layout. It is the value beside every page; the one of the document is their mean.
- **Content found**: share of the original ink that is also in the rebuilt page. Pieces in excess lower it.
- **Missing and extra pieces**: how many parts of the original are absent, wholly or in part, and how many are repeated or too long.
- **Similar layout**: how much the ink falls in the same areas of the sheet, with a tolerance of about 2.5 mm on an A4.
- **CER and WER**: percentage of wrong characters (*Character Error Rate*) and words (*Word Error Rate*). They are the real error, computed only if you paste the correct text.

Apart from added words, a box is reported when it has lost about 15-20% of its text (25% if it has up to three lines), 35% of a table, or 60% of a formula or picture, and when it has about 35% more text. Smaller losses, such as a few words in a paragraph or one row of a large table, are not seen. The comparison does not say whether the words are right: for that see [Checking the words too](#checking-the-words-too).

### Words added by a model

A language model can write words that are not on the sheet: a sentence, a row of a table, a "not". The words of each text and table are compared with the quick reading that PP-OCRv6 made to find the boxes, already there before the OCR starts. What has no match is shown in the **Verifica** step, marked in the rebuilt page, and in red in the **Altri modelli** step.

These words are reported and stay in the document, because the quick reading can be wrong: only you, looking at the original, can be certain. Nothing is reported when:

- the added part is shorter than three letters or digits;
- the box has ink that the quick reading skipped, so the words may really be there;
- the quick reading of the box is not confident, as with handwriting;
- the box is a formula, a stamp or a picture. Formulas read differently by two models still stand out in the last step.

Measured on 402 texts and 16 tables read by the five models, all synthetic pages: single words, short phrases, rows and cells added on purpose were always found, a whole sentence in 401 cases out of 402. The 801 boxes as the models had read them gave no false alarm.

### Checking the words too

**Modello di similarità** (similarity model), in the settings, adds a second check to the comparison described above. It is chosen for each document. With a result on screen, another choice only does the check again, and the opinions already given by a model are kept:

- **Solo immagini**, `image` (default): no other check.
- **PP-OCRv6**, `pp-ocrv6`: it reads both images, and the two readings are compared character by character. It finds misread words. If the reader misreads the original it can report a difference that does not exist, and if the model and the reader make the same mistake the difference is not seen: this is more likely with PP-StructureV3, which belongs to the same family.
- **MiniCPM-OCR Jev**, `minicpm-ocr-jev`, and **Jev-Vision 2B**, `jev-vision`: a decision model (JEV) looks at each box in the original and in the result and says whether they hold the same text. The interface shows one more metric and, in the **Verifica** step, the list of boxes to check. It says whether a box differs, not where, so it is a second opinion and not a replacement.

PP-OCRv6 found all the 36 boxes altered on purpose out of 54, in Italian and Polish, in about 4 seconds per page. The JEV models take some seconds per box. Asking them about a whole page at once does not work: at that scale letters are too small.

### The two JEV models

| | Jev-Vision 2B | MiniCPM-OCR Jev |
|---|---|---|
| Made for | any question with a list of answers | one question: is this the right transcription? |
| Used here for | captions and similarity | similarity only: it cannot find captions |
| What it sees | the original and the rebuilt box, as one image | the original, the text and the rebuilt box |
| Formulas | not asked | yes |
| Runs in | Docker Model Runner | a container of its own, about 3 GB of RAM while it works |
| Licence | "mixed-source-research" | Apache 2.0 |
| Languages declared | English | English and Chinese |
| Alterations found | 34 of 42 | **41 of 42** |
| one character or digit changed | 12 of 14 | 13 of 14 |
| one word or cell removed | 8 of 14 | 14 of 14 |
| one word or row added | 14 of 14 | 14 of 14 |
| Right boxes reported by mistake | 2 of 14 | **0 of 14** |
| AUROC: 100 is perfect, 50 is chance | 90.6 | **98.5** |
| Time for each box, median on 4 cores | about 6 seconds | about 4 seconds |

Both saw the same 56 pairs: 14 boxes of synthetic pages (11 texts in Italian, one in Polish, a table and a formula), each right and altered in three ways. The probability below which a box is reported is 0.4 for Jev-Vision and 0.8 for MiniCPM-OCR Jev. The second was chosen on these same pairs: at 0.5 it finds 39 of 42, still without mistakes. On a three-page document read correctly it reported none of the 60 boxes, in about 5 minutes. It is a small trial, so results on real documents may differ. The alteration it missed is an *i* turned into a *j* under the sum of a formula.

The `jev` container of MiniCPM-OCR Jev starts empty and takes less than 100 MB of RAM. The model is downloaded when you ask for it with the button in the settings (1.95 GB) and is kept in the `jev` volume. The first question loads it, and at the end of the check it leaves the memory. To use the larger version of the same model, not tried here, write `http://jev:8002@openbmb/MiniCPM-OCR-Jev-gguf:Q8_0` in `SIMILARITY_MODELS`. The same container runs any other model written with its address, one at a time.

In the API the check is `POST /api/runs/{id}/verify` with `{"similarity": "minicpm-ocr-jev"}`.

## Other metrics

- **Text found again** (content mode): share of the lines of the quick PP-OCRv6 reading that are also in the Markdown. Below 85% the page is reported, and so is one where more than a quarter of the words are only in the Markdown.
- **Words as in the PDF**: comparison with the text already in the PDF, if any.
- **Generation speed**: measured by llama.cpp, without the time spent reading the image.
- **Layout confidence**: mean of the detector scores.
- **Blocks already read**: boxes left as they were, taken from a previous reading by the same model. They take no time.

The first use of a model includes loading it into memory: to compare times, repeat the run.

## Settings

Copy `.env.example` to `.env`, change what you need, then run `docker compose up -d`. The variables in the file are active and hold the default values, so the copy works as it is:

| Variable | Default | Use |
|---|---|---|
| `PORT` | `8080` | port of the app |
| `BIND` | `127.0.0.1` | address it listens on |
| `THREADS` | `4` | threads used by the models |
| `LAYOUT_MODELS` | all the [layout models](#layout-models) | models that can find the boxes, separated by commas (see [Choosing the models](#choosing-the-models)) |
| `OCR_MODELS` | the five of the table above | models that can read the text, separated by commas |
| `DESCRIPTION_MODELS` | Qwen3-VL 2B, Qwen3-VL 4B | models that can write the descriptions, separated by commas |
| `DECISION_MODELS` | Jev-Vision 2B, Qwen3-VL 2B | models that can look for the captions, separated by commas |
| `SIMILARITY_MODELS` | `image`, `pp-ocrv6`, `minicpm-ocr-jev`, `jev-vision` | ways to check the words, separated by commas |
| `FORMULA_MODEL` | `PP-FormulaNet_plus-S` | formula model of PP-StructureV3 |

The server of a model is written in front of it, in the same lists: see [Where the models run](#where-the-models-run).

A variable with the same name already set in the shell wins over the `.env` file.

### DPI

The initial value is 150. Higher DPI help with small print. Scans are never enlarged, so the interface only shows the options that are useful for the uploaded file:

- **PNG and JPG**: the resolution written in the file is used. If it is missing, or is a placeholder such as 72 or 96, it is estimated from the chosen sheet size.
- **Scanned PDFs**: the image inside each page is measured, and the most detailed one counts.
- **PDFs with visible text or no large image**: all options stay, because they have no resolution of their own.

### Document language

It is chosen in the interface for each document: Italian (default) or Polish. It is passed to PP-StructureV3 and written in the DOCX, so that the spell checker uses the right language. The vision models recognise the language by themselves and have no such setting. For Italian and Polish PP-StructureV3 uses the same model for the Latin alphabet, so the reading does not change. Descriptions are always in Italian.

## Known limits

- In the content mode the numbers of a chart that are not printed on it are estimated, so they are close but not exact. A list with several levels can lose its indents. Tables with merged cells are written in HTML inside the Markdown, because Markdown has none.
- Descriptions are generated and can contain errors, especially on charts and on the words of stamps: read them again.
- Signatures are recognised with rules on the ink, because the layout models have no class for them. Signatures over text can be missed.
- DOCX, DOC and PDF keep columns, sizes, alignment, colours and proportions, but only use fonts compatible with Arial or Times. Descriptions make the document longer, so it can take more pages than the original.
- Columns nested in other columns are rebuilt one after the other.
- Documents processed with a version older than the steps above cannot be opened: load them again.

## Troubleshooting

- **Model Runner not connected**: check `curl http://localhost:12434/models`. If it answers there but not from the app, a firewall blocks the traffic from the Docker network to port 12434 of the host.
- **PP-StructureV3 not reachable**: `docker compose logs structure`.
- **A server that does not answer**: its address is in the notice. If it is a container, `docker compose up -d` and `docker compose logs` with its name, such as `jev`. If it is another computer, try `curl https://gpu.example.com:5000/v1/models` from this one. When it answers again, come back to the window of the app: there is no need to reload the page.
- **Delete the documents and models of the app**: `docker compose down -v`.

## Tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r app/requirements.txt pytest httpx2
pytest tests
```

They also need `pandoc`, LibreOffice Writer and the Liberation fonts. `tests/samples` holds two synthetic scans, in Italian: `report` with every type of element, `formatting.jpg` with bold, italic, alignments and nested lists.

## Contributing

Code, comments, API and documentation are in English.

| Path | Content |
|---|---|
| `app/bestocr/` | web API (`main.py`), page preparation (`pages.py`), boxes (`boxes.py`), run queue (`engine.py`), reconstruction, exports, verification |
| `app/static/` | interface, plain JavaScript modules without a build step |
| `app/static/locales/` | texts shown to the user, one file per language |
| `structure/` | PP-StructureV3 service |

No sentence for the user is written in the code: the server sends message keys with their arguments, and the interface looks them up in the locale file. To translate the interface, copy `app/static/locales/it.json`, translate the values and set `LOCALE` in `app/bestocr/config.py`. The prompts in `engine.py` that generate the descriptions ask for Italian and must be changed separately. A language selector is planned.
