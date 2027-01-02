# syntax=docker/dockerfile:1
FROM python:3.14-slim

WORKDIR /app

# ONNX Runtime reports usage to Microsoft unless told not to.
ENV ORT_DISABLE_TELEMETRY=1

# Made first: ADD would create it with the files' own mode, which nobody but root can enter.
RUN mkdir -p /models

# Model files first: they are large and never change, so later edits don't download them again.
ADD --checksum=sha256:7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5 --chmod=644 \
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx /models/kokoro.onnx
ADD --checksum=sha256:bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d --chmod=644 \
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin /models/voices.bin

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt

RUN groupadd -r -g 1000 alfr3d && useradd -r -u 1000 -g alfr3d alfr3d

COPY server.py ./

USER alfr3d

EXPOSE 5004

CMD ["python", "server.py"]
