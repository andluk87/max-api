"""Offline checks for the temporary chat helper. No external tunnel or Docker."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import subprocess as sp

import pytest

spec = spec_from_file_location('temporary_chat', Path(__file__).resolve().parents[1] / 'scripts/test-chat-link.py')
script = module_from_spec(spec)
spec.loader.exec_module(script)


def test_tunnel_requires_registration_and_a_quick_hostname(monkeypatch):
    logs = iter(['https://outside.example Registered tunnel connection',
                 'https://local-test.trycloudflare.com',
                 'https://local-test.trycloudflare.com\nRegistered tunnel connection'])
    monkeypatch.setattr(script.sp, 'run', lambda *a, **kw: sp.CompletedProcess([], 0, stdout=next(logs)))
    monkeypatch.setattr(script.time, 'sleep', lambda delay: None)
    assert script.wait_for_tunnel('stub') == 'https://local-test.trycloudflare.com'
    assert list(logs) == []


@pytest.mark.parametrize('failed', [True,False])
def test_proxy_first_and_only_disposable_link_revoked(monkeypatch, tmp_path, failed):
    monkeypatch.setattr(script, 'backend', lambda: ('b'*64,'host'))
    monkeypatch.setattr(script.Path, 'home', lambda:tmp_path)
    monkeypatch.setattr(script, 'running', lambda name:True)
    monkeypatch.setattr(script.sp, 'run', lambda *args,**kw:sp.CompletedProcess([],0))
    monkeypatch.setattr(script.time, 'sleep', lambda delay:None)
    monkeypatch.setattr(script,'LIMIT',0)
    monkeypatch.setattr(script,'wait_for_tunnel',lambda name:'https://test.trycloudflare.com')
    steps = []
    def docker(command,*args,**kwargs):
        if command=='exec':
            action,name,port,ident = args[-4:]
            steps.append(action)
            if action=='prepare':
                return '33990'
            if action=='filter' and failed:
                raise RuntimeError('filter unavailable')
            if action=='create':
                return script.json.dumps({'id':'a'*32,'token':'maxchat_'+'x'*43})
            if action=='revoke':
                assert ident == 'a'*32
        elif command=='run':
            assert not any(a in ('-p','-P','--publish','--publish-all') for a in args)
            if script.TUNNEL in args:
                assert args[-1]=='http://127.0.0.1:33990'
                steps.append('tunnel')
            else:
                assert script.NGINX in args
                steps.append('nginx')
        elif command=='stop':
            steps.append('stop-'+args[-1].split('-')[-1])
        else:
            pytest.fail('unexpected Docker operation')
    monkeypatch.setattr(script,'docker',docker)
    if failed:
        with pytest.raises(RuntimeError,match='filter unavailable'):
            script.main()
        assert steps==['prepare','nginx','filter','stop-proxy']
    else:
        script.main()
        assert steps==['prepare','nginx','filter','tunnel','create','stop-tunnel','stop-proxy','revoke']
