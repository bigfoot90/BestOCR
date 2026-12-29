[Documentation](README.md)

# Limits and troubleshooting

## Known limits

- In the content mode the numbers of a chart that are not printed on it are estimated, so they are close but not exact. A list with several levels can lose its indents. Tables with merged cells are written in HTML inside the Markdown, because Markdown has none.
- Descriptions are generated and can contain errors, especially on charts and on the words of stamps: read them again.
- Signatures are recognised with rules on the ink, because the layout models have no class for them. Signatures over text can be missed.
- DOCX, DOC and PDF keep columns, sizes, alignment, colours and proportions, but only use fonts compatible with Arial or Times. Descriptions make the document longer, so it can take more pages than the original.
- Columns nested in other columns are rebuilt one after the other.
- Documents processed with a version older than the five steps cannot be opened: load them again.
- It has been tried on synthetic and public pages, with Chrome. DOCX files were opened with LibreOffice, not with Microsoft Word.

## Troubleshooting

- **Model Runner not connected**: check `curl http://localhost:12434/models`. If it answers there but not from the app, a firewall blocks the traffic from the Docker network to port 12434 of the host.
- **PP-StructureV3 not reachable**: `docker compose logs structure`.
- **A server that does not answer**: its address is in the notice. If it is a container, `docker compose up -d` and `docker compose logs` with its name, such as `jev`. If it is another computer, try `curl https://gpu.example.com:5000/v1/models` from this one. When it answers again, come back to the window of the app: there is no need to reload the page.
- **A red notice says that the model has not read the boxes**: its server refuses them, and the reason is at the end of the notice. If it refuses the first three the reading stops, because the model cannot run there: go back to the boxes and choose another one. If it refuses only some, they stay pictures in the document: go back to the boxes and press **Conferma e avvia OCR** to ask for those again, without reading the others twice.
- **A model stops with `Unsupported device`**, in that notice or in `docker model logs`: the graphics card cannot run it. Have it run on the processor, in the container `jev`, by writing [its address](configuration.md#where-the-models-run) before the model: `http://jev:8002@paddleocr-vl`.
- **Delete the documents and models of the app**: `docker compose down -v`.
