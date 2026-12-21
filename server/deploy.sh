#!/bin/sh
# Updates the desk companion server on the Home Assistant box (or any Docker host reached by ssh).
#
#   ./deploy.sh                      uses braden@192.168.1.5
#   ./deploy.sh user@host            another host
#   ./deploy.sh user@host rollback   go back to the image that was running before the last update
#
# It builds the image on this machine for the box's processor, sends it over ssh, and swaps the
# container. The box's own data and config (calendar link, Google sign-ins, start page, photos)
# live in /share/desk-companion there and are never copied over or touched. Needs key-based ssh
# and sudo without a password on the box; nothing is pushed to a registry.
set -eu

HOST="${1:-braden@192.168.1.5}"
ACTION="${2:-update}"
IMAGE=desk-companion-server
SHARE=/mnt/data/supervisor/share/desk-companion   # /share/desk-companion as the host sees it
PORT=8080
cd "$(dirname "$0")"

remote() { ssh -o BatchMode=yes "$HOST" "sudo -n sh -c '$1'"; }

start() {
    remote "docker rm -f desk-companion >/dev/null 2>&1; docker run -d --name desk-companion \
        --restart unless-stopped -p $PORT:8080 -p 127.0.0.1:53682:53682 \
        -v $SHARE/config:/config -v $SHARE/data:/data $IMAGE:$1 >/dev/null"
}

if [ "$ACTION" = rollback ]; then
    echo "Going back to the previous image on $HOST"
    start previous
else
    ARCH=$(ssh -o BatchMode=yes "$HOST" uname -m)
    case "$ARCH" in x86_64) PLATFORM=linux/amd64 ;; aarch64 | arm64) PLATFORM=linux/arm64 ;; *) echo "unknown processor: $ARCH"; exit 1 ;; esac
    echo "Building for $PLATFORM"
    docker buildx build --quiet --platform "$PLATFORM" -t "$IMAGE:deploy" --load . >/dev/null
    echo "Sending the image to $HOST"
    remote "docker image inspect $IMAGE:amd64 >/dev/null 2>&1 && docker tag $IMAGE:amd64 $IMAGE:previous || true"
    docker save "$IMAGE:deploy" | gzip | ssh -o BatchMode=yes "$HOST" "gunzip | sudo -n docker load" >/dev/null
    remote "docker tag $IMAGE:deploy $IMAGE:amd64"
    start amd64
fi

ADDRESS="${HOST#*@}"
for attempt in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if curl -s -m 2 "http://$ADDRESS:$PORT/healthz" >/dev/null; then
        echo "Running: http://$ADDRESS:$PORT/  (display: http://$ADDRESS:$PORT/display)"
        exit 0
    fi
    sleep 2
done
echo "The server did not answer on http://$ADDRESS:$PORT. To go back: ./deploy.sh $HOST rollback"
exit 1
