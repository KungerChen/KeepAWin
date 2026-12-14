"""Loopback-only HTTP facade for the Vue client."""
from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from datetime import date
import inspect
import os
from pathlib import Path
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlcipher3 import Error as StorageError
from starlette.concurrency import run_in_threadpool

from . import growth, hardware, tuning
from .mobile import Mobile
from .report_export import export_report
from .llm import AIError
from .notify import DeliveryFailed, ReceiptUnknown
from .service import COPY, ROOT, Journal


@contextmanager
def exclusive(directory):
    """A stopped process loses this OS lock without needing to clean up a PID file."""
    directory.mkdir(exist_ok=True, parents=True)
    with (directory / "instance.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_NB | fcntl.LOCK_EX)
        except OSError:
            raise RuntimeError("archive_in_use") from None
        yield


def failure(code,status):
    return JSONResponse({"code":code,"detail":COPY.get(code,COPY["invalid_request"])},status_code=status)


def _bool(value):
    return value is True or value is False


def routes(journal):
    store = journal.archive
    ai = journal.analysis
    week = journal.weekly
    backups = journal.backups
    pref = journal.preferences

    projects = journal.projects
    periods = journal.periods

    def report_file(source, report_id, fmt, confirmed):
        if confirmed is not True:
            raise ValueError("export_confirmation")
        types={"md":"text/markdown","svg":"image/svg+xml","pdf":"application/pdf"}
        if fmt not in types:
            raise ValueError("invalid_report_format")
        report = source.get_report(report_id)
        body = export_report(report,fmt)
        name = f"KeepAWin-{report['period']}-{report['start']}-to-{report['as_of']}-v{report['version']}.{fmt}"
        return Response(body,media_type=types[fmt],
                        headers={"Content-Disposition":f'attachment; filename="{name}"'})

    def period_generate(period, end, start=None, as_of=None, project_id=None, publish=False):
        return periods.generate_report(period,end,start=start,as_of=as_of,
                                       project_id=project_id,publish=publish)

    def make_backup(recovery, auto=False):
        if not _bool(auto):
            raise ValueError("invalid_request")
        return backups.create(recovery,auto=auto)

    def test_email():
        if journal.demo:
            raise ValueError("demo_no_send")
        result = pref.test_email()
        if not result["ok"]:
            raise ValueError(result.get("error_code") or "delivery_failed")
        return result

    def receipts():
        return [dict(r,notification_id=r["id"]) for r in journal.notifications.list_notifications()]

    def reviews():
        jobs = week.list_reviews()
        with journal.db.transaction() as c:
            counts=dict(c.execute("""SELECT i.job_id, COUNT(*) FROM weekly_job_items i
                      JOIN weekly_differences d ON i.review_id=d.review_id
                      WHERE d.state='automatic' GROUP BY i.job_id"""))
        for job in jobs:
            for state in ("running","queued","retry"):
                if job["counts"].get(state,0):
                    job["state"]=state
                    break
            if job["id"] in counts:
                job["counts"]["automatic"]=counts[job["id"]]
        return jobs

    def get_auto_dedup():
        with journal.db.transaction() as conn:
            flag=conn.execute("SELECT value FROM weekly_scheduler WHERE key='auto_deduplicate_tags'").fetchone()
            return flag is None or flag[0]=="1"

    def resolve(difference_id,action,value=None):
        return week.resolve(difference_id,action,value=value)

    def wizard(profile_id):
        selected = ai.config(profile_id)
        result = hardware.wizard(ROOT,selected)
        result["comparison"] = tuning.recommend(ROOT,ai.models()["profiles"],metrics=result["metrics"],
                                                evidence_dir=ROOT/"docs/evidence")
        return result

    def probe(profile_id):
        config=ai.config(profile_id)
        result=journal.ai.capabilities(config)
        if result.get("available"):
            # Only a synthetic string is used for an explicit capability check.
            try:
                journal.ai.analyze("完成了一次跑步训练。",{"健康运动":["运动"]},config)
                result.update(checked="structured_response", inference=True)
            except AIError as exc:
                result.update(inference=False,error=exc.code)
        return result

    def export(fmt,confirmed=False):
        body=store.export(fmt,confirmed)
        safe_ext = "md" if fmt=="markdown" else fmt
        return Response(body,media_type="application/octet-stream",headers={
            "Content-Disposition":f'attachment; filename="KeepAWin-{date.today()}.{safe_ext}"'})

    return {
        "projects":projects.state, "project_save":projects.save, "project_link":projects.link,
        "project_remove":projects.remove, "project_merge":projects.merge,
        "project_timeline":projects.timeline, "project_suggestions":projects.suggestions,
        "rule_preview":projects.preview, "rule_confirm":projects.confirm,"rule_toggle":projects.toggle,
        "periods":periods.list_reports, "period_report":periods.get_report,
        "period_generate":period_generate, "period_evidence":periods.report_evidence,
        "period_publish":lambda report_id:periods.publish_report(report_id),
        "report_export":lambda report_id,fmt,confirmed=False:report_file(week,report_id,fmt,confirmed),
        "period_export":lambda report_id,fmt,confirmed=False:report_file(periods,report_id,fmt,confirmed),
        "growth":lambda year=None,as_of=None,report_id=None:growth.view(journal,year,as_of,report_id),
        "entries":ai.entries, "entry":store.get, "create":store.create, "edit":store.edit,
        "best":store.set_best, "delete":store.delete, "lock":store.lock, "unlock":store.unlock,
        "history":store.history, "analysis_history":ai.history, "reanalyze":ai.reanalyze,
        "draft":store.draft, "save_draft":store.save_draft, "clear_draft":store.clear_draft,
        "categories":store.categories, "add_category":store.add_category, "category":store.update_category,
        "review":journal.review, "reviews":reviews, "differences":week.list_differences,
        "resolve":resolve, "arbitrate":journal.arbitrate,
        "set_auto_dedup":week.set_auto_dedup,"get_auto_dedup":get_auto_dedup,
        "undo_automatic":lambda job_id:week.undo_automatic(job_id),
        "reports":lambda period=None:week.list_reports(period=period,metadata_only=True), "report":journal.report, "generate":journal.generate,
        "publish":journal.publish, "evidence":week.report_evidence, "retry_summary":journal.retry_summary,
        "models":ai.models,"model_add":ai.add,"model_remove":ai.remove,
        "model_route":ai.route,"model_rollback":ai.rollback,"capabilities":probe,
        "wizard":wizard, "hardware":lambda:hardware.snapshot(ROOT,detailed=True),
        "channels":pref.channels.read,"channel_save":pref.channels.configure,
        "channel_revoke":pref.channels.revoke,"channel_check":pref.channels.check,
        "channel_receipt":lambda notification_id:pref.channels.reconcile(notification_id),
        "settings":pref.read, "settings_save":pref.save, "test_email":test_email,
        "receipts":receipts,
        "receipt_decision":lambda notification_id,action:journal.notifications.retry_or_confirm(notification_id,action),
        "backups":backups.list, "backup":make_backup, "preview":backups.preview,
        "restore":backups.restore,"auto_backup":backups.enabled,"auto_backup_off":backups.disable,
        "export":export,"health":lambda:dict(ok=not journal.last_errors, errors=journal.last_errors.copy())
    }


def create_app(data_dir=None, *, port=8789, demo=False, worker=True, ai=None, web_dir=None,
               mobile_origin=None, mobile_port=8791, mobile_web_dir=None, tour=False):
    mode = "tour" if tour else "demo" if demo else "data"
    data_dir = Path(data_dir or ROOT/".local"/mode).resolve()
    web_dir = Path(web_dir or ROOT/"web"/"dist")
    if any(data_dir == (ROOT/".local"/other).resolve() for other in ("tour","demo","data") if other != mode):
        raise ValueError("invalid_archive_mode")
    url = f"http://127.0.0.1:{port}"
    journal = Journal(data_dir,url,demo=demo,ai=ai)
    token = secrets.token_urlsafe(32)
    if tour and not demo:
        raise ValueError("demo_only")
    if mobile_origin and port == mobile_port:
        raise ValueError("mobile_port_conflict")
    hub=Mobile(journal,origin=mobile_origin,port=mobile_port,web_dir=mobile_web_dir)

    @asynccontextmanager
    async def lifespan(app):
        with exclusive(data_dir):
            marker = data_dir/"demo-only"
            if marker.exists()!=demo and (data_dir/"archive.db").exists():
                raise RuntimeError("archive_mode_mismatch")
            if demo:
                marker.touch()
            try:
                journal.initialize()
                if demo:
                    from .demo import seed
                    if tour:
                        from .tour import seed_tour
                        seed_tour(journal)
                    else:
                        seed(journal)
                if mobile_origin:
                    journal._safe("mobile",hub.start)
                if worker:
                    journal.start()
                yield
            finally:
                try:
                    hub.stop()
                finally:
                    journal.close()

    app = FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.state.journal = journal
    app.state.token = token
    app.state.mobile=hub
    actions = routes(journal)
    actions.update(hub.routes())
    allowed_hosts={f"127.0.0.1:{port}",f"localhost:{port}"}
    if port==80:
        allowed_hosts.update(["127.0.0.1","localhost"])

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        client = request.client
        h=request.headers
        host=h.get("host","").lower()
        if (not client or client.host not in {"127.0.0.1","::1"} or host not in allowed_hosts
                or h.get("origin", "http://"+host) != "http://"+host
                or h.get("sec-fetch-site") == "cross-site"):
            return failure("forbidden",403)
        if request.method not in ("GET","HEAD"):
            if (request.method!="POST" or h.get("content-type","").split(";")[0].strip()!="application/json"
                    or not secrets.compare_digest(h.get("x-keepawin","").encode(),token.encode())):
                return failure("forbidden",403)
            length = h.get("content-length","")
            if not length.isdecimal() or len(length)>8 or int(length)>1024*1024:
                return failure("entry_too_large",413)
        response = await call_next(request)
        response.headers.update({
            "Cache-Control":"no-store",
            "Content-Security-Policy":"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                      "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff",
            "X-Frame-Options":"DENY"})
        return response

    @app.get("/api/session")
    def session():
        return {"token":token,"today":date.today().isoformat(),"demo":demo}

    @app.post("/api/{name}")
    async def dispatch(name:str, request:Request):
        fn=actions.get(name)
        if not fn:
            return failure("invalid_request",404)
        try:
            params = await request.json()
            if not isinstance(params,dict):
                raise ValueError("invalid_request")
            for key in ("entry_id","category_id","field","text","q","name","profile_id","request_id","recovery","project_id","target_id","rule_id","device_id"):
                if key in params and params[key] is not None and not isinstance(params[key],str):
                    raise ValueError("invalid_request")
            for key in ("revision","report_id","difference_id","notification_id","job_id"):
                if key in params:
                    if type(params[key]) is str and params[key].isascii() and params[key].isdecimal():
                        params[key]=int(params[key])
                    if type(params[key]) is not int or not 0<params[key]<2**63:
                        raise ValueError("invalid_request")
            for key in ("best","confirmed","active","enabled","publish","auto","write","fee_confirmed","authorized"):
                if key in params and not _bool(params[key]):
                    raise ValueError("invalid_request")
            inspect.signature(fn).bind(**params)
            result=await run_in_threadpool(fn, **params)
            if name in {"create","edit","reanalyze","model_route","model_rollback","category","add_category"}:
                journal.wake.set()
            return result if result is not None or name=="draft" else {"ok":True}
        except AIError as exc:
            return failure(exc.code,503)
        except (DeliveryFailed,ReceiptUnknown):
            return failure("delivery_failed",502)
        except (TypeError,ValueError,KeyError,AttributeError,OverflowError,RecursionError) as exc:
            code=str(exc)
            if code not in COPY:
                if name in ("restore","preview","backup"):
                    code="invalid_backup" if name!="backup" else "invalid_recovery"
                elif name in ("delete","edit","best"):
                    code="conflict"
                else:
                    code="invalid_request"
            return failure(code,409 if code in ("conflict","draft_conflict") else 400)
        except (StorageError,OSError):
            return failure("storage_error",503)
        except Exception:
            return failure("server_failure",500)

    if web_dir.is_dir():
        app.mount("/",StaticFiles(directory=web_dir,html=True),name="web")
    return app
