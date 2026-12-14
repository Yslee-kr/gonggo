# -*- coding: utf-8 -*-
"""노트북 작업 스케줄러가 매일 실행: 잡코리아 수집(collect.py) → 결과를 GitHub 저장소(Yslee-kr/gonggo)에 올림.
클라우드 예약 작업이 이 저장소의 data.json·cache.json·meta.json·status.json을 읽어 웹페이지에 게시한다.
저장소 크기가 계속 커지지 않도록 커밋은 하나만 유지한다(매번 덮어쓰고 강제 push).
"""
import datetime, json, os, shutil, subprocess, sys

D = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(D, 'run.log')
ENV = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
PY = sys.executable.replace('pythonw.exe', 'python.exe')
OUTS = ['data.json', 'cache.json', 'meta.json']
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)  # 작업 스케줄러 실행 때 검은 창이 뜨지 않게
GIT = shutil.which('git') or r'C:\Program Files\Git\cmd\git.exe'


def now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def log(m):
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(now() + ' ' + m + '\n')


def run(args, timeout=None):
    try:
        p = subprocess.run(args, cwd=D, env=ENV, capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=timeout, creationflags=NOWIN)
        rc, out = p.returncode, (p.stdout or '') + (p.stderr or '')
    except subprocess.TimeoutExpired:
        rc, out = 124, 'timeout %ss' % timeout
    tail = out.strip().splitlines()[-1] if out.strip() else ''
    log('%s -> %d %s' % (' '.join(os.path.basename(x) for x in args[:3]), rc, tail[:300]))
    return rc, tail


def main():
    open(LOG, 'w', encoding='utf-8').close()
    log('start')
    run([GIT, 'pull', '--ff-only'], 300)
    shutil.rmtree(os.path.join(D, 'out'), ignore_errors=True)
    ok, msg = False, ''
    for _ in range(3):
        rc, tail = run([PY, 'collect.py', 'list', '--out', 'out'], 3600)
        if rc == 0:
            break
    else:
        msg = '목록 수집 3회 실패: ' + tail
    if not msg:
        for _ in range(20):
            rc, tail = run([PY, 'collect.py', 'finish', '--out', 'out', '--cache', 'cache.json',
                            '--prev-meta', 'meta.json', '--budget', '3000'], 3600)
            if rc != 3:
                break
        if rc == 0:
            for f in OUTS:
                shutil.copyfile(os.path.join(D, 'out', f), os.path.join(D, f))
            ok, msg = True, '정상'
        else:
            try:
                abort = json.load(open(os.path.join(D, 'out', 'meta.json'), encoding='utf-8')).get('abort', '')
            except Exception:
                abort = ''
            msg = 'finish 종료 코드 %d: %s' % (rc, abort or tail)
    with open(os.path.join(D, 'status.json'), 'w', encoding='utf-8') as f:
        json.dump({'ok': ok, 'msg': msg, 'at': now()}, f, ensure_ascii=False)
    log('result ok=%s %s' % (ok, msg))
    run([GIT, 'add', '-A'], 300)
    run([GIT, 'commit', '--amend', '-m', 'update ' + now()], 300)
    run([GIT, 'push', '--force'], 600)


if __name__ == '__main__':
    main()
