FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
RUN apt-get update \
 && apt-get install -y --no-install-recommends git=1:2.39.5-0+deb12u3 ripgrep=13.0.0-4+b2 fd-find=8.6.0-3 \
 && ln -s /usr/bin/fdfind /usr/local/bin/fd \
 && git config --system safe.directory '*' \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/pi
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --omit=dev \
 && ln -s /opt/pi/node_modules/.bin/pi /usr/local/bin/pi
COPY settings.json models.json /opt/pi-agent/
COPY provider_proxy.mjs /opt/pi/provider_proxy.mjs
RUN node -e 'const p = (d) => Buffer.from(JSON.stringify(d)).toString("base64url"); require("fs").writeFileSync("/opt/pi-agent/auth.json", JSON.stringify({"openai-codex": {type: "oauth", access: p({alg: "none"}) + "." + p({"https://api.openai.com/auth": {chatgpt_account_id: "placeholder"}, exp: 4102444800}) + ".placeholder", refresh: "placeholder", expires: 4102444800000, accountId: "placeholder"}}))' \
 && mkdir -m 700 /signin && chown node:node /signin
ENV PI_CODING_AGENT_DIR=/tmp/pi-agent PI_OFFLINE=1 HOME=/tmp
USER node
WORKDIR /tmp
ENTRYPOINT ["sh", "-c", "cp -a /opt/pi-agent/. \"$PI_CODING_AGENT_DIR\" && exec timeout -k 10 \"$AGENTIC_PI_SECONDS\" pi \"$@\"", "pi"]
