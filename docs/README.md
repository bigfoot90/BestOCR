# BestOCR documentation

BestOCR turns scans into editable documents. These pages follow the order in which you need them:

1. [Getting started](getting-started.md): install it and read a first document.
2. [Using the app](using-the-app.md): the two modes, the five steps, the interface.
   - [Captions and descriptions](descriptions.md) of pictures, stamps and signatures.
   - [Verification](verification.md) of the result.
3. [Configuration](configuration.md): the variables, the models to choose from and the servers that run them.
4. [Models](models.md): what each one is good at, measured.
5. [How it works](how-it-works.md): containers, path of a page, API.
6. [Technical decisions](decisions.md): why it is made like this.
7. [Limits and troubleshooting](troubleshooting.md).

## Names in the interface

The interface is in Italian. These pages use its words, in bold, with a translation the first time. The most common ones:

| Italian | English |
|---|---|
| **Fedele**, **Contenuto** | the two modes: faithful, content |
| **Documento**, **Riquadri**, **Risultato**, **Verifica**, **Altri modelli** | the five steps: document, boxes, result, check, other models |
| **Impostazioni** | settings, the panel on the left |
| **Conferma e avvia OCR** | confirm the boxes and start the recognition |
| **Nuova scansione** | new scan |
| **Modello Vision**, **Modello Pipeline** | the model that reads |
| **Modello di layout** | the model that finds the boxes |
| **Descrivi gli elementi grafici** | describe pictures, stamps and signatures |
| **Modello delle descrizioni** | the model that writes the descriptions |
| **Modello decisionale** | the model that looks for the caption of a picture |
| **Modello di similarità** | how the words of the result are checked |
| **Fedeltà** | fidelity: how much of the original is in the result, and in its place |

The pictures were taken with a synthetic document of three pages, made for the tests.
