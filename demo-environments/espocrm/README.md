# EspoCRM demo environment

This demo uses the pinned official EspoCRM 9.2.4 image with MariaDB 11.4.10. The application binds to loopback on port 18682. Bootstrap seeds seven synthetic accounts through EspoCRM's native REST API.

Create a private env file and start the stack:

```sh
umask 077
demo_env="$HOME/.local/share/workflowcapture-private/espocrm.env"
mkdir -p "$(dirname "$demo_env")"
if [ ! -e "$demo_env" ]; then
  {
    printf 'ESPO_ADMIN_LOGIN=admin\n'
    printf 'ESPO_ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    printf 'ESPO_DB_PASSWORD=%s\n' "$(openssl rand -hex 24)"
  } > "$demo_env"
fi
docker compose -f demo-environments/espocrm/compose.yml --env-file "$demo_env" up -d
```

Wait for `http://127.0.0.1:18682/` to become available, then run the benchmark with the shared interpreter:

```sh
/home/samer/.local/share/workflowcapture-private/venv/bin/python demo-environments/espocrm/seed.py --env-file "$demo_env"
/home/samer/.local/share/workflowcapture-private/venv/bin/python benchmarks/espocrm/espocrm_benchmark.py verify --env-file "$demo_env" --account "Alder Ridge Labs" --output-dir benchmarks/espocrm/observed
```

The seed script reports only account names and native IDs. Verification updates the selected account in the browser and confirms the result through the native REST API.
