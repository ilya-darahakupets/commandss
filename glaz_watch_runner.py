import sys, json, hashlib, importlib.util, time
from pathlib import Path

def send(kind,data):
    print(json.dumps([kind,data],ensure_ascii=True),flush=True)

class Channel:
    def send(self,event):
        send(*event)
    def close(self):
        pass

if __name__=='__main__':
    try:
        mode=sys.argv[1]
        if mode not in ('check','scan','self-test'):raise ValueError('Invalid mode')
        path=Path(__file__).resolve().with_name('glaz_atm_watch_51_original.py')
        if hashlib.sha256(path.read_text(encoding='utf-8-sig').rstrip('\n').encode()).hexdigest()!='0d620137da9b531792e8610027396c168e647ddb4f16baf6952733e1db039fc9':
            raise RuntimeError('ATM Watch integrity check failed')
        spec=importlib.util.spec_from_file_location('glaz_atm_watch_51_original',path)
        mod=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if mode=='self-test':
            send('ready',str(len(mod.GROUPS)))
        else:
            mod.worker(mode,Channel())
    except Exception as exc:
        send('error',str(exc))
