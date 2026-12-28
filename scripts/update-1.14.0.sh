#!/usr/bin/env bash
# Run in the original installation directory, including for archive installations.
set -euo pipefail
umask 022
repo=https://github.com/andluk87/max-api.git
release=01a85ed0e966b49ee8c7445788a85d6ad99b93fd
fail() { printf '%s\n' "$*" >&2; exit 1; }
[[ -f compose.yaml && -f .env && -f VERSION && -f app/auto_relays.py ]] ||
  fail 'Откройте прежний каталог установки с compose.yaml и .env.'
command -v git >/dev/null || fail 'Для обновления требуется Git.'
compose=(docker compose -f compose.yaml)
for file in compose.news.yaml compose.build-network.yaml compose.host-network.yaml; do
  if [[ -f $file ]]; then compose+=(-f "$file"); fi
done
"${compose[@]}" config --quiet
cid=$("${compose[@]}" ps -q max-api)
[[ -n "$cid" && "$cid" != *$'\n'* ]] ||
  fail 'В этом Compose-проекте должен работать один контейнер max-api. Проверьте имя проекта.'
check_version() {
  "${compose[@]}" exec -T max-api python -c '
import json, sys, urllib.request
def read(path):
    with urllib.request.urlopen("http://127.0.0.1:8087/"+path, timeout=4) as r:
        return json.load(r)
assert read("healthz")["ok"] is True
spec = read("openapi.json")
assert spec["info"]["version"] == sys.argv[1]
if sys.argv[1] == "1.14.0":
    assert "destination_chat_ids" in spec["components"]["schemas"]["AutoRelay"]["properties"]
' "$1"
}
if check_version 1.14.0 2>/dev/null; then
  echo 'MAX API v1.14.0 уже работает. Обновите страницу через Ctrl+F5.'
  exit 0
fi
check_version 1.13.8 || fail 'Это обновление предназначено для сервера v1.13.8.'
services=(max-api)
if [[ -n $("${compose[@]}" ps -q wiki) ]]; then services+=(wiki); fi

backup=$(mktemp -d "$HOME/max-api-backup-1.13.8-XXXXXXXX")
echo "Каталог копии (содержит закрытые данные): $backup"
mkdir -m 700 "$backup/data"
if [[ $(git rev-parse --show-toplevel 2>/dev/null || true) == "$(pwd -P)" ]]; then
  [[ -z $(git status --porcelain --untracked-files=no) ]] ||
    fail 'В Git есть локальные изменения. Сохраните их перед обновлением.'
  git fetch --no-tags "$repo" refs/heads/release-1.14.0
  git merge-base --is-ancestor HEAD "$release" ||
    fail 'Локальная ветка разошлась с версией 1.14.0. Исходники не изменены.'
  git merge --ff-only "$release"
elif [[ $(<VERSION) == '1.13.8' ]]; then
  # Apply just the release diff to ZIP installations, preserving local Compose files.
  git clone --quiet --bare --single-branch --branch release-1.14.0 "$repo" "$backup/release.git"
  git --git-dir="$backup/release.git" diff --binary "$release^" "$release" > "$backup/update.patch"
  git apply --check "$backup/update.patch" || fail 'Файлы отличаются от исходной версии. Обновление не применено.'
  git apply "$backup/update.patch"
fi
[[ $(<VERSION) == '1.14.0' ]] || fail 'Проверьте версию исходников в каталоге установки.'
echo 'Сборка образов при работающем сервере…'
"${compose[@]}" build "${services[@]}"
echo 'Остановка max-api и сохранение данных…'
"${compose[@]}" stop -t 60 max-api
trap 'docker start "$cid" >/dev/null' EXIT
docker cp "$cid:/data/." "$backup/data/"
[[ -s "$backup/data/relays.sqlite" && -s "$backup/data/users.sqlite" ]] ||
  fail 'Не удалось подтвердить резервную копию баз.'
echo "Копия данных сохранена: $backup/data"
# Never restart the old container after the new version has begun its SQLite migration.
trap - EXIT
"${compose[@]}" up -d --no-deps --no-build "${services[@]}" ||
  fail "Проверьте контейнеры. Не запускайте старую версию с обновлённой базой. Копия: $backup/data"
for attempt in {1..60}; do
  if check_version 1.14.0 >/dev/null 2>&1; then
    echo 'MAX API v1.14.0 • Проверка пройдена. Обновите страницу через Ctrl+F5.'
    echo "Копия данных: $backup/data"
    exit 0
  fi
  sleep 2
done
fail "Проверка запуска не прошла. Посмотрите docker logs --tail 60 $("${compose[@]}" ps -aq max-api). Копия: $backup/data"
