# Home Weathermap: Grafana with the forked panel built in. Built by .github/workflows/image.yml.
FROM grafana/grafana:13.3.2@sha256:81556409ba48b2b922e0adb69a2511337d8ba7578f11962eefa6149a2d815101
# Outside /var/lib/grafana, so a data volume there does not hide the plugin.
ENV GF_PATHS_PLUGINS=/opt/homemap-plugins \
    GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS=virgil-homeweathermap-panel
COPY --chown=472:0 dist /opt/homemap-plugins/virgil-homeweathermap-panel
