"""Create a local Compose environment without overwriting existing credentials."""
import argparse
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET_KEYS = ('POSTGRES_PASSWORD', 'DOMAIN_API_KEY', 'TOKEN_ALICE', 'TOKEN_ANTON', 'TOKEN_OLGA', 'TOKEN_BORIS')
DEFAULTS = {'OLLAMA_BASE_URL': 'http://host.docker.internal:11434', 'AGENT_PORT': '8000', 'NIMBUS_DB': 'nimbus'}


def read_env(path):
    if not path.exists():
        return {}
    result = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            k, sep, v = line.partition('=')
            if not sep or not k.strip():
                raise ValueError(f'Unsupported .env line: {k}')
            result[k.strip()] = v.strip().strip('"\'')
    return result


def generate(path, defaults=None):
    existing = read_env(path)
    merged = dict(existing)
    for key in SECRET_KEYS:
        if not merged.get(key):
            merged[key] = secrets.token_hex(24)
    for k, v in (DEFAULTS if defaults is None else defaults).items():
        if not merged.get(k):
            merged[k] = v
    if len(set(merged[k] for k in SECRET_KEYS)) != len(SECRET_KEYS) or any(len(merged[k]) < 24 for k in SECRET_KEYS[1:]):
        raise ValueError('Existing credentials are too short or repeated; inspect local .env (do not share it).')
    if merged != existing:
        # Preserve existing file contents verbatim; only replace missing/empty variables.
        text = path.read_text(encoding='utf-8') if path.exists() else ''
        lines = [line for line in text.splitlines() if not (line.partition('=')[0].strip() in merged and not existing.get(line.partition('=')[0].strip()))]
        lines += [f'{k}={v}' for k,v in merged.items() if not existing.get(k)]
        tmp = path.with_name(path.name + '.tmp-' + secrets.token_hex(6))
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines)+'\n')
        os.replace(tmp, path)
    os.chmod(path, 0o600)
    return merged

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--path', type=Path, default=ROOT/'.env')
    args = p.parse_args()
    generate(args.path)
    print('Local .env ready; existing credentials preserved. Do not upload it.')
