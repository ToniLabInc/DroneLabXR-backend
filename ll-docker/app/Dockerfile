# Learning Locker v2 application (API, UI, worker), built from the upstream
# sources. Learning Locker v2 requires Node.js 8, which only exists for the
# archived Debian 9 (stretch). Configuration comes from environment variables
# set by docker-compose.yml (Learning Locker reads process.env directly).
FROM debian:9

ARG LL_TAG=v2.8.2

# Debian 9 is end-of-life: use the archive mirrors.
RUN sed -i s/deb.debian.org/archive.debian.org/g /etc/apt/sources.list \
    && sed -i 's|security.debian.org|archive.debian.org/|g' /etc/apt/sources.list \
    && sed -i '/stretch-updates/d' /etc/apt/sources.list

RUN apt-get update \
    && apt-get install -y \
        wget \
        procps \
        curl \
        git \
        python \
        build-essential \
        xvfb \
        apt-transport-https \
        unzip \
    && wget -qO- https://deb.nodesource.com/setup_8.x | bash \
    && apt-get install -y --allow-unauthenticated nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g yarn

RUN git clone https://github.com/LearningLocker/learninglocker.git /opt/learninglocker \
    && cd /opt/learninglocker \
    && git checkout "$LL_TAG" \
    && yarn install \
    && yarn build-all \
    && yarn cache clean

WORKDIR /opt/learninglocker

# Pristine copy of the storage layout, used to initialise an empty volume.
# Learning Locker's dotenv loader expects a .env file; the values come from the environment.
RUN cp -r storage storage.template && touch .env

COPY entrypoint.sh /usr/local/bin/ll-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/ll-entrypoint.sh && chmod +x /usr/local/bin/ll-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/ll-entrypoint.sh"]
