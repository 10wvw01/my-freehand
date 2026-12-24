FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends bash ca-certificates git \
 && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir \
    git+https://github.com/microsoft/FreeHand.git@09a407e71fa2f7a193e88983005b41d34ce24b01 \
    'pytest>=8,<9'

COPY poc /opt/apk-agent/poc
ENV PYTHONPATH=/opt/apk-agent/poc
ENV PATH=/usr/local/bin:/usr/bin:/bin

RUN mkdir -p /opt/apk-agent/freehand-main /opt/apk-agent/freehand-worker /workspace/sample /workspace/source_materials /workspace/analysis /workspace/milestones \
 && chmod 700 /opt/apk-agent/freehand-main /opt/apk-agent/freehand-worker

WORKDIR /workspace
CMD ["bash"]