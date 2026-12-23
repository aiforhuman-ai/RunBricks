FROM python:3.12-slim
WORKDIR /build
COPY pyproject.toml LICENSE README.md ./
COPY src ./src
RUN python -m pip install --no-cache-dir ".[studio,postgres]" && useradd --uid 10001 --no-create-home runbricks
WORKDIR /tmp
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["runbricks"]
CMD ["serve","--host","0.0.0.0"]
