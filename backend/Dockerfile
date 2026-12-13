# Multi-stage Dockerfile: compiles C++17 pybind11 AI core and ships slim Python runtime
FROM python:3.12-slim AS cpp-builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    cmake \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN pip install --no-cache-dir pybind11

COPY cpp_ai ./cpp_ai

RUN PYBIND11_DIR=$(python -m pybind11 --cmakedir) && \
    cmake -S cpp_ai -B cpp_ai/build \
        -DCMAKE_BUILD_TYPE=Release \
        -DPython3_EXECUTABLE=$(which python) \
        -Dpybind11_DIR="${PYBIND11_DIR}" \
        -DBEAT_BOMBERMAN_OUTPUT_DIR=/out && \
    cmake --build cpp_ai/build --parallel

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install Python runtime dependencies first for better layer caching
COPY backend/pyproject.toml ./
RUN mkdir -p app && touch app/__init__.py && \
    pip install --no-cache-dir -e .

# Copy Python application source and compiled C++17 pybind11 extension
COPY backend/app ./app
COPY --from=cpp-builder /out/beat_bomberman_cpp*.so ./

RUN useradd --create-home --shell /bin/bash appuser && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
