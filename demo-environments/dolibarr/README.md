# Dolibarr demo environment

This demo uses Dolibarr 22.0.5 with PHP 8.4 and MariaDB 11.4.10. The application binds to loopback on port 18681. Bootstrap uses the official image, enables native modules in Dolibarr administration, and seeds seven synthetic customers through its REST API.

From the repo root, create a private env file once. Keep it for repeat runs against the existing database volume.

```sh
umask 077
demo_env="$HOME/.local/share/workflowcapture-private/dolibarr.env"
mkdir -p "$(dirname "$demo_env")"
if [ ! -e "$demo_env" ]; then
  {
    printf 'DOLI_ADMIN_LOGIN=admin\n'
    printf 'DOLI_ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    printf 'DOLI_DB_PASSWORD=%s\n' "$(openssl rand -hex 24)"
  } > "$demo_env"
fi

docker compose -f demo-environments/dolibarr/compose.yml --env-file "$demo_env" up -d
python -m pip install -e .
python -m playwright install chromium
```

Wait for the native login page at `http://127.0.0.1:18681/`. Initial database setup can take several minutes. Then seed and verify:

```sh
python demo-environments/dolibarr/seed.py --env-file "$demo_env"
```

The script prints the synthetic customer names and native IDs. It stores its API key alongside the env file with user-only permissions. The key belongs to the local demo administrator. Preserve the env and key files with the corresponding Compose volumes.
