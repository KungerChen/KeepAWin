"""Repeat cold, warm and unload measurements during isolated archive work."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from time import monotonic

from keepawin.benchmark import main as benchmark
from keepawin.service import Journal
from keepawin.demo import seed


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--output",required=True,type=Path)
    opts,_=parser.parse_known_args()
    with TemporaryDirectory() as tmp:
        journal=Journal(tmp,"http://127.0.0.1:8789",demo=True)
        journal.initialize()
        seed(journal)
        stop=threading.Event()
        latencies=[]
        errors=[]
        def work():
            i=0
            while not stop.is_set():
                try:
                    stamp=monotonic()
                    journal.archive.save_draft(f"Synthetic {i}","2026-12-28")
                    journal.analysis.entries()
                    journal.weekly.list_reports()
                    latencies.append(monotonic()-stamp)
                    i+=1
                except Exception as e:
                    errors.append(type(e).__name__)
                stop.wait(1)
        thread=threading.Thread(target=work)
        thread.start()
        try:
            benchmark()
        finally:
            stop.set()
            thread.join()
            journal.close()
        data=json.loads(opts.output.read_text("utf8"))
        data['archive_load']={"rounds":len(latencies), "errors":errors,
                              "max_round_s":round(max(latencies,default=0),4),
                              "operations":["write-draft","read-archive","read-reports"]}
        opts.output.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
        assert latencies and not errors


if __name__=="__main__":
    main()
