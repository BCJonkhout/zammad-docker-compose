# hadolint global ignore=DL3002,DL3006,DL3008
# (zelfde redenen: basisimage en gebruiker komen van upstream; apt haalt bewust de laatste securityversie)
# checkov:skip=CKV_DOCKER_2:healthchecks horen bij de diensten in compose
# checkov:skip=CKV_DOCKER_7:de basisimage komt met vaste versie uit BASE_IMAGE (compose)
# checkov:skip=CKV_DOCKER_8:gebruiker van de upstream-image-entrypoint blijft ongewijzigd
ARG BASE_IMAGE=ghcr.io/zammad/zammad:7.2.3
FROM ${BASE_IMAGE}

USER root

# The upstream image can lag behind Debian security updates. Upgrade only the nginx packages and
# fail the build when the minimum revision is not installed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade nginx nginx-common \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' nginx)" ge 1.26.3-3+deb13u12 \
    && rm -rf /var/lib/apt/lists/*

COPY --chown=zammad:zammad prudai-support.css /opt/zammad/app/assets/stylesheets/custom/prudai-support.css
COPY --chown=zammad:zammad prudai-logo.png /opt/zammad/public/prudai-logo.png
COPY --chown=zammad:zammad prudai-logo.png /opt/zammad/public/assets/prudai-logo.png
COPY --chown=zammad:zammad prudai-favicon.png /opt/zammad/public/prudai-favicon.png
COPY --chown=zammad:zammad prudai-favicon.png /opt/zammad/public/assets/prudai-favicon.png
COPY --chown=zammad:zammad prudai-favicon.png /opt/zammad/public/apple-touch-icon.png
COPY --chown=zammad:zammad prudai-favicon.png /opt/zammad/public/favicon.png
COPY --chown=zammad:zammad application.html.erb /opt/zammad/app/views/layouts/application.html.erb
COPY --chown=zammad:zammad knowledge_base.html.erb /opt/zammad/app/views/layouts/knowledge_base.html.erb
COPY --chown=zammad:zammad prudai_chat.rb /opt/zammad/config/initializers/prudai_chat.rb
COPY prudai-entrypoint.sh /usr/local/bin/prudai-entrypoint
RUN chmod +x /usr/local/bin/prudai-entrypoint

ENTRYPOINT ["/usr/local/bin/prudai-entrypoint"]
