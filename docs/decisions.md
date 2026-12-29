[Documentation](README.md)

# Technical decisions

Each choice with its reason, what it costs and what was left out. The numbers come from trials made with this app on 4 cores without a graphics card, on synthetic and public pages. Your documents may give different ones.

## The computer it was made for

Everything follows from the first requirement: a common Linux computer with an Intel processor, 4 cores, 20 GB of RAM and no graphics card, and documents that must not leave it.

- **Small vision models, compressed (GGUF), on llama.cpp.** Docker Model Runner uses this engine on a CPU. It downloads the models and shares them with the other programs of the computer.
- **As few models in memory as possible.** Three of them together filled 16 GB in a trial. The app frees those it does not need before each step, and turns off the archive of past requests of llama.cpp, which grew up to 8 GB for each model without being of any use here: every image is new.
- **The work is a queue, and the results arrive piece by piece.** A page takes a minute or more, so pages appear as they are read, the download starts with the last page and the descriptions come after.

## Boxes first, then the reading

Many tools give the page to a model and take what comes back. Here finding the boxes and reading them are two separate jobs, and the user confirms the boxes in between.

- **What is lost is lost at the boxes.** A stamp or a paragraph without a box does not reach the result, whatever model reads. Correcting a box takes seconds, reading again takes minutes.
- **Every model reads the same boxes**, so the comparison is about the words and not about how the page was divided.
- **Position, picture, stamp and signature** come from the boxes. From a whole page a vision model gives back only text.
- **Cost**: one more step before the recognition. If you change nothing it is one click.

After a correction only the changed boxes are read and checked again, because the answers are kept with the crop they belong to.

### The layout model is separate, and there are ten

A detector made only for this finds the boxes in about a second. [Ten were measured](models.md#layout-models) and PP-DocLayoutV4 won, but the others stay as choices, because a kind of document may suit another one. Two were left out for their licence. One is already inside the image, without a download, and works only for programs that use the API when the chosen model cannot arrive. It is not in the list: on the same 48 pages it put 83% of the ink in the right box against 97%, with 0.40 of the boxes found against 0.86. Signatures are found with rules on the ink, because none of them has a class for signatures.

### Why PP-OCRv6 is there too

It is a small and fast reader. It gives what the vision models do not: the exact place and size of each line, from which come font sizes, paragraphs and lists. The same reading then shows the [words added by a model](verification.md#words-added-by-a-model), at no extra cost.

Its text used to replace that of a model that did not answer. A model that could not even start then gave a complete document in a few seconds, and looked fast. Now PP-OCRv6 is [a model to choose](models.md#the-classic-ocr) like the others, and what a model does not read stays a picture.

It does not know tables and formulas. They can be left to [another model](models.md#tables-and-formulas-by-another-model), chosen by the user, because without a graphics card a vision model takes seconds for each box and most boxes are plain text. There is no variable for this choice: the models are those of `OCR_MODELS`, already written there with their server.

## Two modes

A contract and a text for a language model need different things. The faithful mode keeps the form: stamps, signatures and columns are part of a legal document. The content mode keeps the words and their order, and lets the model divide the page by itself, in one request.

There is one screen for both, because the document and most of the settings are the same, and the result of one is kept when you go to the other.

Only **Xiaomi-OCR-0** reads whole pages here. Of the four vision models it is the only one made for this too. The authors of the others describe pipelines with boxes, and on whole pages they lose the structure:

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

What you save is the work on the boxes, and the text does not depend on them. Compared with PaddleOCR-VL, the first of the vision models in the faithful mode, it is faster: 72 seconds against 98 on the four pages read by both. The pages were three in Italian, one in Polish and three in English from OmniDocBench, on 4 cores. Letters in small print need the page at 1.6 megapixels: at 1.0 it was about 10 seconds faster, but in Polish the words found fell from 97% to 90%.

## Descriptions from a separate model

The models that read are trained to transcribe. [Asked to describe](models.md#vision-and-pipeline-models) a photo, a stamp and a signature, only one out of four was right on all three, and not in Italian. So a general vision model writes the descriptions: Qwen3-VL 2B, right on all three in Italian.

- They do not depend on who reads the text: every version of the document has the same ones.
- They can be asked for, or taken off, without reading the text again.
- **Cost**: a second model to download, and the time to load it after the reading.

Qwen3-VL is not among the models that read, although it could: it was tried in that list and taken out. You can add it by its reference.

Pictures with their own caption are skipped, because a second description would be redundant. Finding out whether a text beside a picture is its caption is a question with few answers, so a [decision model](descriptions.md#captions) is asked only when position and wording are not enough.

## The check compares images

The first version of the check read the original again with another OCR and compared the words. It gave high values that said little: two readers can be right about the words of a page and nobody notices that a table is missing.

Now the app compares the original and the rebuilt page as images, whole. It answers the question that matters in the first place: is everything there? It does not depend on any reader. The words are a second question, with [its own choice](verification.md#checking-the-words-too).

- **Cost**: small losses inside a box, under about 15-20% of a paragraph, are not seen.
- **Descriptions stay out of the comparison**, because they are not in the original.

### Additions are reported, not removed

A language model can write words that are not on the sheet. The app removes only what is certainly not there: it does not send a box of empty paper, and does not ask for the data of a chart in the faithful mode. All the rest is shown in red and stays in the document, because the only proof against it is another reading, which can be wrong too. In a legal document a word removed by mistake is worse than one reported for nothing.

## The settings are read from lists

Every job has a list of models in a variable, `*_MODELS`, and all the lists follow the same rules: the first entry is the initial choice, and a list with one entry hides the choice.

- **Who installs the app decides what can be chosen, who uses it chooses for each document.** One variable does both.
- **The `models` section of Docker Compose is not used.** Every model has to be written there by hand, and a variable cannot fill it. The app calls the API of Docker Model Runner instead, which also lets it download models from the interface and [set their context](configuration.md#model-context-in-dmr).
- **The first entries are the models tested the most**, not the newest.

### The server is written with the model

Before, there was a variable for the address of each service. One address for each list was not enough: a computer with a graphics card may run only one model of a list, and the others stay here. So [the address goes in front of the model](configuration.md#where-the-models-run), and the variables with the addresses are gone.

- **The app recognises the server from its answers**, so there is nothing else to write. It downloads models only where the server can do it.
- **Without an address nothing changes**: the model runs on this computer, and no document leaves it.
- **Cost**: a long list is harder to read, and an address used by two models is written twice.

## Three places where models run

One would be simpler, but none of them runs everything:

| Where | Why |
|---|---|
| Docker Model Runner | the vision models. It is a plugin of Docker, installed and updated with it, and the models can be used by other programs too |
| `structure` container | PP-StructureV3 is not one model but a chain of small ones, on PaddlePaddle. With onnxruntime its documentation asks to turn the formulas off. It is apart from the app because its image weighs 1.7 GB, and because in this way its memory can be freed |
| `llama-cpu` container | the models that the graphics card used by Docker Model Runner cannot run, such as Qwen3-VL on an old Intel one. The app does not move a model to the processor by itself: who installs it decides, by writing the address |
| `jev` container | MiniCPM-OCR Jev answers only on the endpoint `/v1/systemone` of llama.cpp, which [Docker Model Runner does not forward](models.md#decision-models-and-docker-model-runner). The container uses the llama.cpp already inside the image of Docker Model Runner, so there is no other program to build. It can run the other vision models too, if you write its address before them |

The layout models and PP-OCRv6 are light and always needed, so they run inside the app, on onnxruntime.

### Ubuntu and not Alpine

Alpine Linux is known for small images, so the app was built on it too. It worked, at about the same speed, but the image was larger:

| | Ubuntu, as before | Alpine | Ubuntu, now |
|---|---|---|---|
| `app` | 1639 MB | 1779 MB | **1193 MB** |
| `structure` | 2043 MB | not possible: PaddlePaddle has no version for it | **1734 MB** |

The base is a small part of the total: 84 MB for Ubuntu 24.04 and 9 MB for Alpine. LibreOffice, OpenCV and the engines of the models are the rest, and Alpine has LibreOffice and OpenCV only with their graphical interface. Ubuntu has a LibreOffice without it. What made the images lighter was taking away the windows of OpenCV, with OpenGL and Qt, that nobody sees in a container.

## Models left out

- **HunyuanOCR 1.5**: its [licence](https://huggingface.co/tencent/HunyuanOCR/blob/main/LICENSE) does not apply in the European Union, in the United Kingdom and in South Korea.
- **PP-DocLayout-M and S, Surya, docforensics-layout**: see [Layout models](models.md#layout-models).
- **Jev-Vision 2B is in**, with a warning: its licence is for research. It comes before Qwen3-VL 2B, which has no such limit, because it was more accurate in our small trials. Neither is used until you choose it: at the start the captions are told by their position only.

## Interface

- **Plain JavaScript, without a build step.** The interface is a few modules served as they are: to change it you need an editor.
- **All the texts are in one file**, and the server sends keys instead of sentences, so a translation does not touch the code.
- **The document has the space.** Few settings, no explanations beside them, bars as thin as possible: the interface has to work at 1024 x 768 and below.
- **The place to look at is shown on the page**, with a red frame on the sheet and in the minimap, rather than in a list of messages.

## Privacy

- The app listens only on the computer it runs on, until you change `BIND`. It has no password, so opening it to the network is your choice.
- The statistics that onnxruntime sends by default are turned off.
- User names and passwords written in the address of a server are never sent to the browser.
