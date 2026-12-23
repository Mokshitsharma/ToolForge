FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir .

# Builds download arbitrary URLs and run generated code: only publish this port
# behind authentication (or keep it on localhost).
EXPOSE 8000
CMD ["toolforge", "serve", "--host", "0.0.0.0", "--port", "8000"]
