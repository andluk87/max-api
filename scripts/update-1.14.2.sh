#!/usr/bin/env bash
# Run in the original installation directory, including for archive installations.
set -euo pipefail
umask 022
repo=https://github.com/andluk87/max-api.git
release=de5bd2e02121f2b724571d464de385e5ee29ba16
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
server_version() {
  "${compose[@]}" exec -T max-api python -c '
import json, urllib.request
def read(path):
    with urllib.request.urlopen("http://127.0.0.1:8087/"+path, timeout=4) as r:
        return json.load(r)
if read("healthz")["ok"] is not True:
    raise SystemExit("Ошибка проверки /healthz")
spec = read("openapi.json")
version = spec["info"]["version"]
if version == "1.14.2" and "destination_chat_ids" not in spec["components"]["schemas"]["AutoRelay"]["properties"]:
    raise SystemExit("В API нет поддержки нескольких получателей")
if version == "1.14.2" and "/api/news/yandex-connect" not in spec["paths"]:
    raise SystemExit("В API нет подключения YandexGPT")
print(version)
'
}
current=$(server_version) || fail 'Не удалось определить версию работающего сервера.'
case "$current" in
  1.14.2)
    echo 'MAX API v1.14.2 уже работает. Обновите страницу через Ctrl+F5.'
    exit 0 ;;
  1.11.[12]|1.12.[0-7]|1.13.[0-8]|1.14.[01]) ;;
  *) fail "Для v$current нет проверенного перехода на 1.14.2. Сервер не изменён." ;;
esac
source_version=$(<VERSION)
# A build can be retried after the sources were updated but before the new container started.
[[ "$source_version" == "$current" || "$source_version" == 1.14.2 ]] ||
  fail "В папке версия $source_version, контейнер запускает $current. Проверьте каталог установки."
echo "Обновление MAX API v$current → v1.14.2"
services=(max-api)
if [[ -n $("${compose[@]}" ps -q wiki) ]]; then services+=(wiki); fi

backup=$(mktemp -d "$HOME/max-api-backup-$current-XXXXXXXX")
echo "Каталог копии (содержит закрытые данные): $backup"
mkdir -m 700 "$backup/data"
if [[ $(git rev-parse --show-toplevel 2>/dev/null || true) == "$(pwd -P)" ]]; then
  [[ -z $(git status --porcelain --untracked-files=no) ]] ||
    fail 'В Git есть локальные изменения. Сохраните их перед обновлением.'
  git fetch --no-tags "$repo" refs/heads/release-1.14.2
  git merge-base --is-ancestor HEAD "$release" ||
    fail 'Локальная ветка разошлась с версией 1.14.2. Исходники не изменены.'
  git merge --ff-only "$release"
elif [[ "$source_version" != 1.14.2 ]]; then
  # Several commits share a VERSION. Check the entire cumulative patch before writing files.
  git clone --quiet --bare --single-branch --branch release-1.14.2 "$repo" "$backup/release.git"
  history=(git --git-dir="$backup/release.git" --work-tree="$PWD" -c core.fileMode=false)
  patch="$backup/update.patch"
  for base in $("${history[@]}" rev-list --first-parent "$release^"); do
    [[ $("${history[@]}" show "$base:VERSION" 2>/dev/null) == "$current" ]] || continue
    # A patch can apply to the wrong build when only the surrounding lines match.
    # Compare the affected files against the candidate in the private clone's index.
    "${history[@]}" read-tree "$base"
    mapfile -t files < <("${history[@]}" diff --name-only "$base" "$release" -- . ':!compose.yaml')
    "${history[@]}" diff --quiet -- "${files[@]}" scripts/update-1.14.0.sh scripts/update-1.14.1.sh tests/test_update_114.py || continue
    "${history[@]}" diff --binary "$base" "$release" -- "${files[@]}" > "$patch"
    if git apply --check "$patch" 2>/dev/null; then
      git apply "$patch"
      break
    fi
  done
fi
[[ $(<VERSION) == 1.14.2 ]] ||
  fail "Не найдена подходящая сборка v$current. Проверьте локальные изменения в файлах."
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
  if live=$(server_version 2>/dev/null) && [[ "$live" == 1.14.2 ]]; then
    echo 'MAX API v1.14.2 • Проверка пройдена. Обновите страницу через Ctrl+F5.'
    echo "Копия данных: $backup/data"
    exit 0
  fi
  sleep 2
done
fail "Проверка запуска не прошла. Посмотрите docker logs --tail 60 $("${compose[@]}" ps -aq max-api). Копия: $backup/data"
