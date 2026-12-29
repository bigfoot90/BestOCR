# BestOCR

Local web application that turns PNG, JPG and PDF scans without text into editable documents. It runs on CPU, in Docker containers, with the models served by Docker Model Runner (DMR) or by [another server](docs/configuration.md#where-the-models-run).

The interface is in Italian for now. All its texts are in one file, so [translations](#contributing) are easy to add.

![The result beside the original, with the boxes in their colours](docs/images/result.png)

- **Faithful** documents in DOCX, DOC and PDF: columns, tables, formulas, lists, bold and italic, stamps and signatures in their place. Or only the **content**, in Markdown, for a language model.
- **You check the boxes before the reading**, and the app checks the result after it: it shows what is missing and what a model has added by itself.
- **Six models that read**, to compare on the same document, and ten that find the boxes. Pictures, stamps and signatures get a description, if you want it.
- **Everything runs on your computer**, unless you choose a server elsewhere.

> **This branch** is for a computer whose graphics card llama.cpp refuses, such as an Intel one of the Haswell years. The vision models run on the processor, in the container [`llama-cpu`](docs/configuration.md#the-container-llama-cpu), and Docker Model Runner is not needed. Everything else is the same as in `main`.

## Getting started

You need Docker Engine with the Compose plugin and the Model Runner plugin, and about 20 GB of free disk space. From the project folder:

```bash
docker compose up -d --build
```

Open <http://localhost:8080> and drop a document. The first time it lists the models it needs, and downloads them when you confirm. More in [Getting started](docs/getting-started.md).

## Documentation

| Page | What is in it |
|---|---|
| [Getting started](docs/getting-started.md) | installation, first document, access from the network |
| [Using the app](docs/using-the-app.md) | the two modes, the five steps, correcting the boxes, the interface |
| [Captions and descriptions](docs/descriptions.md) | what is described, when, and how to change it |
| [Verification](docs/verification.md) | missing and added pieces, checking the words, metrics |
| [Configuration](docs/configuration.md) | variables, lists of models, where each model runs, context and memory |
| [Models](docs/models.md) | the models of each job, with measurements and licences |
| [How it works](docs/how-it-works.md) | containers, path of a page, formatting, API |
| [Technical decisions](docs/decisions.md) | why it is made like this, and what was left out |
| [Limits and troubleshooting](docs/troubleshooting.md) | what it cannot do, and what to look at when something fails |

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
| `docs/` | documentation, with its pictures in `docs/images/` |

No sentence for the user is written in the code: the server sends message keys with their arguments, and the interface looks them up in the locale file. To translate the interface, copy `app/static/locales/it.json`, translate the values and set `LOCALE` in `app/bestocr/config.py`. The prompts in `engine.py` that generate the descriptions ask for Italian and must be changed separately. A language selector is planned.
