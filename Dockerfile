FROM python:3.12-slim

RUN apt-get update && \
    apt-get install -y \
        git \
        curl \
        build-essential \
        python3-dev \
        && rm -rf /var/lib/apt/lists/*

RUN curl -sSL https://install.python-poetry.org | python3 -
ENV PATH="/root/.local/bin:$PATH"

WORKDIR /rsfc

# Dependencies first, so this layer is reused while pyproject.toml/poetry.lock don't change
COPY pyproject.toml poetry.lock README.md ./
RUN poetry install --no-root

# Code from the build context: your local checkout, a git URL or the release in CI
COPY . .
RUN poetry run pip install .

RUN poetry run python -m nltk.downloader wordnet

RUN poetry run somef_core configure -a

RUN mkdir -p /rsfc/rsfc_output
VOLUME /rsfc/rsfc_output

ENTRYPOINT ["poetry", "run", "rsfc"]