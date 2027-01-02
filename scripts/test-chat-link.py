#!/usr/bin/env python3
"""Temporary, guest-only MAX chat over a Cloudflare Quick Tunnel. Linux + local Docker."""
import json
from pathlib import Path
import re
import secrets
import signal
import subprocess as sp
import sys
import tempfile
import time

NGINX = 'nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce'
TUNNEL = 'cloudflare/cloudflared@sha256:1984c699f48667554b8249e4f4953bf3d217ec20a9f6974a3770fb79712087e4'
LIMIT = 3600
CONFIG = r"""
worker_processes 1;
pid /tmp/nginx.pid;
error_log stderr warn;
events { worker_connections 256; }
http {
    client_body_temp_path /tmp/body;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    server {
        listen 127.0.0.1:PORT_NUMBER;
        server_tokens off;
        access_log off;
        client_max_body_size 64k;
        client_body_buffer_size 64k;
        client_body_timeout 20s;
        proxy_pass_request_headers off;
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_cache off;
        proxy_connect_timeout 5s;
        proxy_read_timeout 25m;
        proxy_redirect off;
        proxy_hide_header Set-Cookie;
        proxy_hide_header Cache-Control;
        add_header Cache-Control "no-store" always;
        add_header Referrer-Policy "no-referrer" always;
        add_header X-Content-Type-Options nosniff always;
        add_header X-Frame-Options DENY always;
        add_header Content-Security-Policy "default-src 'none'; script-src 'self'; font-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'" always;

        location / {
            return 404;
        }

        # Приглашение находится после # и обрабатывается в браузере.
        location ~ "^/(chat|ui/(theme[.]js|bootstrap[.]min[.]css|style[.]css|guest[.]css|ai-chat[.]js|guest[.]js|login-scene[.]svg|onest-(latin|cyrillic)[.]woff2))$" {
            if ($request_uri != $uri) { return 404; }
            if ($request_method !~ "^(GET|HEAD)$") { return 405; }
            proxy_pass_request_body off;
            proxy_set_header Content-Length "";
            proxy_pass http://127.0.0.1:8087$uri;
        }

        location ~ "^/api/ai-chat(/stop)?$" {
            if ($request_uri != $uri) { return 404; }
            set $operation "$request_method:$uri";
            if ($operation !~ "^((GET|POST|DELETE):/api/ai-chat|POST:/api/ai-chat/stop)$") { return 405; }
            # Пропускаем только формат гостевой ссылки. Действительность и отзыв
            # проверяет MAX API. Административный ключ не должен иметь формат maxchat_.
            if ($http_authorization !~ "^Bearer maxchat_[A-Za-z0-9_-]{43}$") { return 401; }
            proxy_set_header Authorization $http_authorization;
            proxy_set_header Content-Type application/json;
            proxy_pass http://127.0.0.1:8087$uri;
        }
    }
}
"""

# Only the disposable token is returned to the local terminal. The admin key
# stays inside max-api. No redirect, proxy environment or URL from a browser.
LOCAL = r"""
import http.client, json, os, re, socket, sys
action, name, port, ident = sys.argv[1:]
key = os.environ['API_KEY']
if re.fullmatch(r'maxchat_[A-Za-z0-9_-]{43}', key):
    sys.exit('Формат ключа администратора совпадает с форматом приглашения.')
def call(path, method='GET', obj=None, auth=None, via_proxy=False, status=200):
    c = http.client.HTTPConnection('127.0.0.1', int(port) if via_proxy else 8087, timeout=6)
    headers = {'Authorization': 'Bearer '+auth} if auth else {}
    if obj is not None:
        headers['Content-Type'] = 'application/json'
    c.request(method,path,json.dumps(obj).encode() if obj is not None else None,headers)
    response = c.getresponse()
    data = response.read()
    c.close()
    if response.status != status:
        sys.exit('Ошибка проверки ' + path + ', HTTP ' + str(response.status))
    return data

if action == 'filter':
    for path in ('/', '/api/admin/chat-links', '/api/status', '/api/overview', '/openapi.json', '/ui/admin.js', '/ui/overview.js'):
        call(path, via_proxy=True, status=404)
    call('/api/ai-chat', via_proxy=True, status=401)
    call('/api/ai-chat', auth='invalid', via_proxy=True, status=401)
    page = call('/chat', via_proxy=True)
    if b'panel-ai-chat' not in page or b'panel-admin' in page:
        sys.exit('Проверка изоляции не пройдена.')
    sys.exit(0)
info = json.loads(call('/openapi.json'))['info']
if info.get('title')!='MAX User Account API' or info.get('version') not in ('1.14.3', '1.14.4', '1.14.5', '1.14.6'):
    sys.exit('Дождитесь установки MAX API 1.14.3, 1.14.4, 1.14.5 или 1.14.6.')
links = '/api/admin/chat-links'
current = json.loads(call(links, auth=key))['links']
if action == 'prepare':
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        print(sock.getsockname()[1])
elif action == 'create':
    link = json.loads(call(links, 'POST', {'name': name}, key, status=201))
    token = link['token']
    if not re.fullmatch(r'maxchat_[A-Za-z0-9_-]{43}', token):
        sys.exit('Неверный формат приглашения.')
    call('/api/ai-chat', auth=token, via_proxy=True)
    print(json.dumps({'id': link['id'], 'token':token}))
elif action == 'revoke':
    for item in current:
        mine = (item['id'] == ident) if ident else (item['name'] == name)
        if mine and re.fullmatch('[a-f0-9]{32}', item['id']):
            call(links + '/' + item['id'], 'DELETE', auth=key)
"""


def docker(*args, source=None, timeout=25):
    result = sp.run(['docker', *args], input=source, text=True, stdout=sp.PIPE, timeout=timeout)
    if result.returncode:
        raise RuntimeError('Не удалась команда docker ' + args[0])
    return result.stdout.strip()


def backend():
    if not Path('compose.yaml').is_file() or Path('VERSION').read_text().strip() not in ('1.14.3', '1.14.4', '1.14.5', '1.14.6'):
        raise RuntimeError('Сначала завершите установку MAX API 1.14.3, 1.14.4, 1.14.5 или 1.14.6 в этой папке.')
    cmd = ['compose']
    for path in ('compose.yaml', 'compose.news.yaml', 'compose.build-network.yaml', 'compose.host-network.yaml'):
        if Path(path).is_file():
            cmd.extend(['-f', path])
    cid = docker(*cmd, 'ps', '-q', 'max-api')
    if not re.fullmatch('[a-f0-9]{64}', cid):
        raise RuntimeError('Нужен один работающий контейнер max-api.')
    def field(template):
        return docker('inspect', '-f', template, cid)
    if Path(field('{{index .Config.Labels "com.docker.compose.project.working_dir"}}')).resolve() != Path.cwd():
        raise RuntimeError('Контейнер принадлежит другой папке.')
    host = field('{{.HostConfig.NetworkMode}}') == 'host'
    ports = json.loads(field('{{json .NetworkSettings.Ports}}')) or {}
    if host or any(p['HostIp'] not in ('127.0.0.1','::1') for p in (ports.get('8087/tcp') or [])):
        print('Внимание! Проверьте, что извне нет прямого доступа к 8087. Тест не меняет сеть панели.')
    return cid, 'host' if host else 'container:' + cid


def running(name):
    selector = 'id=' + name if re.fullmatch('[a-f0-9]{64}', name) else 'name=^/' + name + '$'
    return bool(docker('ps', '--quiet', '--filter', selector))


def wait_for_tunnel(tunnel):
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        logs = sp.run(['docker', 'logs', '--tail', '120', tunnel], text=True,
                      stdout=sp.PIPE, stderr=sp.STDOUT, timeout=10)
        if logs.returncode:
            break
        match = re.search(r'https://[a-z0-9-]+[.]trycloudflare[.]com\b', logs.stdout)
        if match and 'Registered tunnel connection' in logs.stdout:
            return match.group()
        time.sleep(2)
    raise RuntimeError('Нет соединения с Cloudflare. Проверьте DNS и исходящие подключения к Cloudflare на порту 7844.')


def main():
    cid, network = backend()
    marker = secrets.token_hex(8)
    name = 'Тест ' + marker
    prefix = 'max-chat-test-' + marker
    proxy, tunnel = prefix + '-proxy', prefix + '-tunnel'
    ident = ''
    def local(action, port=0):
        return docker('exec','-i',cid,'python','-',action,name,str(port),ident,source=LOCAL)
    port = int(local('prepare'))
    if port < 1024 or port == 8087 or port > 65535:
        raise RuntimeError('Не удалось подобрать свободный порт.')
    print('Тест на 60 минут. Переписка пройдёт через Cloudflare. Не вводите личные данные.')
    print('Без перезапуска MAX и загрузки моделей. Для остановки нажмите Ctrl+C.')
    for image in (NGINX, TUNNEL):
        if sp.run(['docker','image','inspect',image], stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode:
            print('Загрузка служебного образа ' + image.split('@')[0] + '…')
            docker('pull', image, timeout=300)
    common = ['--network',network,'--read-only','--cap-drop=ALL','--security-opt=no-new-privileges',
              '--tmpfs','/tmp:rw,noexec,nosuid,size=32m,mode=1777','--pull','never']
    started = []
    def launch(label, *args):
        started.append(label)
        docker('run','-d','--rm','--name',label,*common,*args, timeout=60)
    created = False
    with tempfile.TemporaryDirectory(prefix='max-chat-',dir=Path.home()) as folder:
        conf = Path(folder) / 'nginx.conf'
        conf.write_text(CONFIG.replace('PORT_NUMBER',str(port)))
        conf.chmod(0o644)
        try:
            launch(proxy,'--user','101:101','-v',str(conf)+':/etc/nginx/nginx.conf:ro',
                   '--entrypoint','nginx',NGINX,'-g','daemon off;')
            time.sleep(1)
            if not running(proxy):
                raise RuntimeError('Фильтр не запустился.')
            local('filter', port)
            print('Гостевой вход проверен. Создаём временный HTTPS-адрес…')
            launch(tunnel,TUNNEL,'tunnel','--no-autoupdate','--metrics','127.0.0.1:0',
                   '--url','http://127.0.0.1:'+str(port))
            origin = wait_for_tunnel(tunnel)
            if not running(proxy):
                raise RuntimeError('Фильтр остановился.')
            created = True
            link = json.loads(local('create',port))
            token = link['token']
            if not re.fullmatch('maxchat_[A-Za-z0-9_-]{43}',token) or not re.fullmatch('[a-f0-9]{32}',link['id']):
                raise RuntimeError('Не удалось получить ссылку.')
            ident = link['id']
            print('Откройте на телефоне через мобильный интернет. У владельцев одной ссылки общая история.')
            print(origin + '/chat#' + token, flush=True)
            print('Для других гостей заменяйте адрес панели до /chat# в новой ссылке на ' + origin)
            print('Для остановки нажмите Ctrl+C. В панели тест называется «' + name + '».')
            deadline = time.monotonic() + LIMIT
            while time.monotonic() < deadline:
                if not all(running(item) for item in (proxy,tunnel,cid)):
                    raise RuntimeError('Остановился один из контейнеров.')
                time.sleep(4)
        finally:
            for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
                signal.signal(sig,signal.SIG_IGN)
            for item in reversed(started):
                try:
                    if running(item):
                        docker('stop','-t','3',item)
                except (RuntimeError, OSError, sp.TimeoutExpired):
                    print('Проверьте, что контейнер остановлен: ' + item)
            if created:
                try:
                    local('revoke')
                    print('Тестовая ссылка отозвана.')
                except (RuntimeError, OSError, sp.TimeoutExpired):
                    print('Отзовите «' + name + '» в панели администратора.')


if __name__ == '__main__':
    signal.signal(signal.SIGTERM,signal.default_int_handler)
    signal.signal(signal.SIGHUP,signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        print('Тест остановлен.')
    except (OSError,ValueError,RuntimeError,sp.TimeoutExpired) as exc:
        sys.exit('Остановлено. ' + str(exc))
