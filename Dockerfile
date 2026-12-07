FROM python:3.12-slim

WORKDIR /app

COPY server.py character.template.json ./
COPY examples ./examples

# The example character is public and needs no key. Override with -e CHARACTER_FILE=...
ENV CHARACTER_FILE=examples/mila-zima/character.json

# stdio. Glama and desktop clients speak JSON-RPC on stdin.
CMD ["python3", "-u", "server.py"]
