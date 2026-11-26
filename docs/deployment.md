# Deploying to a VPS

The production stack runs with Docker Compose on one server:

| Service | What it does |
|---|---|
| `web` | Gunicorn serving the API on `127.0.0.1:8000`. Runs migrations on start. |
| `worker` | The one Celery worker (emails, push notifications), with Celery beat embedded for the hourly jobs |
| `db` | PostgreSQL 16 (data in the `postgres_data` volume) |
| `redis` | Redis 7: cache and Celery broker |

nginx on the host terminates TLS (Let's Encrypt via certbot) and proxies to `web`.

## 1. Prepare the server (Ubuntu 22.04/24.04)

```bash
sudo apt update && sudo apt install -y nginx certbot python3-certbot-nginx git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER     # log out and back in
```

Firewall: only SSH and web traffic in. (The API, Postgres and Redis are bound to localhost or the Docker network, so they're never exposed.)

```bash
sudo ufw allow OpenSSH && sudo ufw allow 'Nginx Full' && sudo ufw enable
```

Point your API domain's DNS A record (e.g. `api.bondah.org`) at the server IP.

Swap (after cloning the repo in step 2): an emergency buffer so a memory spike slows the host down instead of the kernel killing processes. It is not extra RAM; if swap use stays above zero, the server needs more memory.

```bash
sudo deploy/swap/setup_swap.sh     # 2G swap file, swappiness=10, Redis overcommit fix
```

## 2. Get the code and configure

```bash
git clone https://github.com/Bondah-org2/bondah-backend-api.git
cd bondah-backend-api
cp .env.example .env
nano .env        # set SECRET_KEY, JWT_SECRET_KEY, POSTGRES_PASSWORD, ALLOWED_HOSTS, keys…
```

Secret files (Firebase service account, Google Play key) go in a `secrets/` folder (git-ignored). Mount them by adding them to `docker-compose.yml`, or put the Firebase JSON in `FIREBASE_CREDENTIALS_JSON`.

## 3. Start the stack

```bash
docker compose up -d --build --remove-orphans
docker compose ps                 # all services should be healthy/running
docker compose logs -f web
docker compose exec web python manage.py createsuperuser
```

## 4. nginx + HTTPS

```bash
sudo cp deploy/nginx/bondah.conf /etc/nginx/sites-available/bondah
sudo sed -i 's/api.bondah.org/YOUR_DOMAIN/' /etc/nginx/sites-available/bondah
sudo ln -s /etc/nginx/sites-available/bondah /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d YOUR_DOMAIN
```

Check: `curl https://YOUR_DOMAIN/health/`

## Memory limits

Everything, including Postgres, runs on one server with less than 4 GB of RAM. Every container has a hard RAM cap in `docker-compose.yml`. A container that hits its cap is OOM-killed and restarted by Docker, so one runaway service can't starve Postgres. Containers can't use swap (`memswap_limit` equals `mem_limit`).

| Service | Cap | Notes | `.env` override |
|---|---|---|---|
| `web` | 512 MB | Gunicorn, 3 workers max, each recycled after ~500 requests | `WEB_MEM_LIMIT`, `GUNICORN_WORKERS` |
| `worker` | 448 MB | One Celery worker, one task at a time, beat embedded; a child is recycled after 100 tasks or ~200 MB | `WORKER_MEM_LIMIT`, `CELERY_CONCURRENCY` |
| `db` | 512 MB | shared_buffers 128MB, work_mem 4MB, 40 connections, 2 autovacuum workers | `DB_MEM_LIMIT`, `PG_SHARED_BUFFERS`, `PG_EFFECTIVE_CACHE_SIZE`, `PG_WORK_MEM`, `PG_MAINTENANCE_WORK_MEM`, `PG_MAX_CONNECTIONS` |
| `redis` | 256 MB | maxmemory 128mb, `volatile-lru` | `REDIS_MEM_LIMIT`, `REDIS_MAXMEMORY` |

The caps are ceilings, not reservations; normal use is well under them. The defaults total about 1.7 GB, which leaves about 300 MB for the OS, Docker and nginx on a **2 GB** server. On a **3 GB** server, give the extra mostly to Postgres, since more of the database fits in RAM:

```
DB_MEM_LIMIT=1g
PG_SHARED_BUFFERS=256MB
PG_EFFECTIVE_CACHE_SIZE=768MB
WEB_MEM_LIMIT=640m
```

Redis uses `volatile-lru`: when full it evicts only keys with an expiry (cache entries, task results), never queued Celery tasks. Keep `REDIS_MEM_LIMIT` above `REDIS_MAXMEMORY` for AOF rewrite headroom.

Run only one `worker` container. Don't use `docker compose up --scale worker=N`: beat runs inside it, so every copy would run the hourly jobs again.

Container logs rotate at 3 x 10 MB per service, so they can't fill the disk.

Check usage:

```bash
docker stats --no-stream             # per-container memory vs. cap
free -h                              # host RAM and swap
docker inspect --format '{{.Name}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}' $(docker compose ps -q)
```

## Updating

```bash
git pull
docker compose up -d --build --remove-orphans   # migrations run automatically when web starts
docker image prune -f                           # old images eat disk on a small server
```

## Moving data from the old (Railway) database

```bash
pg_dump --no-owner --no-acl "$OLD_DATABASE_URL" > bondah.sql
docker compose exec -T db psql -U bondah -d bondah < bondah.sql
```

Do this before the first `docker compose up` of `web`, or on an empty database.

## Rate limiting

`deploy/nginx/bondah.conf` limits each IP to 20 requests/second (bursts of 60) for normal traffic, and 20/minute (bursts of 10) on login, registration, OTP, password reset and 2FA endpoints. Extra requests get `429`. Per-user limits (wallet, suggestions, reports) are DRF throttles in `config/settings/base.py`.

nginx overwrites `X-Forwarded-For` with the real client IP so clients can't spoof it. If you ever put Cloudflare proxying or a load balancer in front, update that header handling (nginx `realip` module) or every request will appear to come from the proxy.

To see who is being limited: `sudo grep "limiting requests" /var/log/nginx/error.log | tail`

## Backups

`deploy/backup/pg_backup.sh` dumps Postgres nightly, checks the dump is restorable, keeps 7 days on the server and uploads each dump off-site with rclone.

### Off-site storage (Cloudflare R2)

1. In Cloudflare, create a bucket `bondah-backups` (separate from `bondah-media`) and an API token with **Object Read & Write on that bucket only**.
2. On the server:

```bash
sudo apt install -y rclone
sudo rclone config create r2 s3 provider=Cloudflare \
  access_key_id=YOUR_KEY secret_access_key=YOUR_SECRET \
  endpoint=https://YOUR_ACCOUNT_ID.r2.cloudflarestorage.com no_check_bucket=true
sudo tee /etc/default/bondah-backup >/dev/null <<'EOF'
BACKUP_REMOTE=r2:bondah-backups/db
EOF
```

Optional: create a free check at healthchecks.io (daily, 1 hour grace) and add `BACKUP_PING_URL=https://hc-ping.com/<uuid>` to that file. You get an email if a backup fails or doesn't run.

### Schedule it

```bash
chmod +x deploy/backup/pg_backup.sh
sudo deploy/backup/pg_backup.sh          # run once by hand; check it uploads
( sudo crontab -l 2>/dev/null; echo "30 2 * * * $(pwd)/deploy/backup/pg_backup.sh >> /var/log/bondah-backup.log 2>&1" ) | sudo crontab -
```

### Restore

```bash
rclone copy r2:bondah-backups/db/bondah-YYYYMMDDTHHMMSSZ.dump .   # or use /var/backups/bondah/
docker compose stop web worker
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < bondah-YYYYMMDDTHHMMSSZ.dump
docker compose start web worker
```

Test a restore into a scratch database once after setup, so you know it works before you need it.
