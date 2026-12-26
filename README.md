# MP3 Tagger

Small self-hosted web app (Flask + mutagen) for editing ID3 tags on MP3 files:
all common fields, custom TXXX fields, lyrics, comments, album cover, and bulk edit.

## Deploy
1. In TrueNAS: Apps -> Discover Apps -> Custom App -> Install via YAML, paste `docker-compose.yml` after editing the image name, SMB address and credentials.
2. Open `http://<truenas-ip>:8080`.
