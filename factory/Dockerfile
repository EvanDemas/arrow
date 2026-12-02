FROM node:22-bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-pip git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && ln -s /usr/bin/python3 /usr/local/bin/python
RUN npm install -g @anthropic-ai/claude-code
COPY requirements /tmp/requirements
RUN pip3 install --break-system-packages \
    -r /tmp/requirements/requirements.txt -r /tmp/requirements/requirements-tests.txt
RUN git config --system --add safe.directory /work