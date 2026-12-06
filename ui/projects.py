"""项目：每次调研一个项目，绑定一个本地文件夹。

文件夹结构：
    <folder>/
      project.json     项目元信息
      papers/          论文（PDF + 解析结果 JSON）
      notes/           笔记（Markdown）
      searches/        检索历史（JSON，按时间命名）

项目注册表存在 team/data/projects.json（已 gitignore）。
"""

from __future__ import annotations

import json
import hashlib
import re
import time
import uuid
import threading
from pathlib import Path

from .uploads import UploadStore

SAFE_NAME = re.compile(r"^[\w\u4e00-\u9fff\- .]{1,60}$")


class Project:
    def __init__(self, pid: str, name: str, folder: Path, store: UploadStore) -> None:
        self.pid = pid
        self.name = name
        self.folder = folder
        self.store = store
        self.papers_dir = folder / "papers"
        self.notes_dir = folder / "notes"
        self.searches_dir = folder / "searches"
        self.chats_dir = folder / "chats"

    def summary(self) -> dict:
        return {
            "id": self.pid,
            "name": self.name,
            "folder": str(self.folder),
            "papers": len(self.store.list_papers()),
            "notes": len(list(self.notes_dir.glob("*.md"))) if self.notes_dir.exists() else 0,
        }


def _safe(name: str) -> str:
    name = (name or "").strip()
    if not SAFE_NAME.match(name) or not name.strip("."):
        raise ValueError("名称只能包含中英文、数字、空格、点、横线和下划线（最多 60 字）")
    return name


class ProjectManager:
    def __init__(self, data_dir: Path, llm) -> None:
        self.data_dir = data_dir.resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.data_dir / "projects.json"
        self.llm = llm
        self.chat_lock = threading.RLock()
        self.projects: dict[str, Project] = {}
        self.active_id: str | None = None
        self._load()

    # ------------------------------------------------------------------
    def _load(self) -> None:
        if not self.registry_path.exists():
            return
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except Exception:
            return
        for item in data.get("projects", []):
            folder = Path(item["folder"])
            if not folder.is_absolute():
                folder = self.data_dir / folder
            if folder.exists():
                self.projects[item["id"]] = self._make(item["id"], item["name"], folder)
        active = data.get("active")
        if active in self.projects:
            self.active_id = active

    def _save(self) -> None:
        data = {"active": self.active_id,
                "projects": [{"id": p.pid, "name": p.name, "folder": (str(p.folder.relative_to(self.data_dir))
                                        if p.folder.is_relative_to(self.data_dir) else str(p.folder))}
                             for p in self.projects.values()]}
        self.registry_path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                      encoding="utf-8")

    def _make(self, pid: str, name: str, folder: Path) -> Project:
        (folder / "papers").mkdir(parents=True, exist_ok=True)
        (folder / "notes").mkdir(parents=True, exist_ok=True)
        (folder / "searches").mkdir(parents=True, exist_ok=True)
        (folder / "chats").mkdir(parents=True, exist_ok=True)
        return Project(pid, name, folder, UploadStore(self.llm, directory=folder / "papers"))

    # ------------------------------------------------------------------
    def create(self, name: str, folder: str) -> dict:
        name = _safe(name)
        root = Path(folder).expanduser().resolve()
        if not root.is_absolute():
            raise ValueError("请给出绝对路径")
        root.mkdir(parents=True, exist_ok=True)
        if not root.is_dir():
            raise ValueError("这个路径不是文件夹")
        # 同一个文件夹不重复建项目
        for project in self.projects.values():
            if project.folder == root:
                self.active_id = project.pid
                self._save()
                return project.summary()
        pid = "p" + uuid.uuid4().hex[:12]
        project = self._make(pid, name, root)
        (root / "project.json").write_text(
            json.dumps({"id": pid, "name": name, "created": time.strftime("%Y-%m-%d %H:%M")},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        self.projects[pid] = project
        self.active_id = pid
        self._save()
        return project.summary()

    def activate(self, pid: str) -> dict:
        if pid not in self.projects:
            raise KeyError(pid)
        self.active_id = pid
        self._save()
        return self.projects[pid].summary()

    def remove(self, pid: str) -> None:
        self.projects.pop(pid, None)
        if self.active_id == pid:
            self.active_id = None
        self._save()

    # ------------------------------------------------------------------
    @property
    def active(self) -> Project | None:
        return self.projects.get(self.active_id) if self.active_id else None

    def active_store(self):
        project = self.active
        return project.store if project else None

    def list(self) -> dict:
        return {"active": self.active_id,
                "projects": [p.summary() for p in self.projects.values()]}

    # Chats are explicitly scoped to a project, never inferred from another tab's active state.
    def _chat_project(self, project_id):
        project = self.projects.get(project_id)
        if project is None:
            raise ValueError("请选择有效的项目文件夹")
        return project

    def list_chats(self, project_id):
        project = self._chat_project(project_id)
        chats = []
        with self.chat_lock:
            for path in project.chats_dir.glob("*.json"):
                try:
                    item = json.loads(path.read_text(encoding="utf-8"))
                    chats.append({k: item[k] for k in ("id", "title", "updated")})
                except (OSError, ValueError, KeyError):
                    continue
        return sorted(chats, key=lambda c: c["updated"], reverse=True)

    def read_chat(self, project_id, chat_id):
        if not re.fullmatch(r"[a-f0-9]{32}", chat_id or ""):
            raise ValueError("无效的对话编号")
        path = self._chat_project(project_id).chats_dir / (chat_id + ".json")
        with self.chat_lock:
            if not path.exists(): raise ValueError("该项目中没有这段对话")
            return json.loads(path.read_text(encoding="utf-8"))

    def save_chat(self, project_id, chat_id, messages, draft="", scope="", attachments=None):
        project = self._chat_project(project_id)
        if not isinstance(messages, list) or len(messages) > 1000:
            raise ValueError("对话格式无效或消息过多")
        if any(not isinstance(m, dict) or m.get("role") not in ("user", "assistant") for m in messages):
            raise ValueError("无效的消息")
        chat_id = chat_id or uuid.uuid4().hex
        if not re.fullmatch(r"[a-f0-9]{32}", chat_id): raise ValueError("无效的对话编号")
        title = next((str(m.get("text", "")) for m in messages if m["role"] == "user"), "新对话")[:48]
        if attachments is not None and (not isinstance(attachments,list) or len(attachments)>8
                or any(not isinstance(a,str) or len(a)>1000 for a in attachments)):
            raise ValueError("每次最多选择 8 个文件或笔记")
        record = {"id":chat_id,"title":title,"updated":time.time_ns(),
                  "messages":messages,"draft":str(draft)[:20000],"scope":str(scope)[:500]}
        if attachments is not None: record["attachments"] = list(dict.fromkeys(attachments))
        with self.chat_lock:
            path = project.chats_dir / (chat_id + ".json")
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
            temp.replace(path)
        return record

    def library_files(self, project_id, include_notes=False):
        project = self._chat_project(project_id)
        items = []
        registered = set()
        for paper in project.store.list_papers():
            pid = paper["paper_id"]
            meta = project.store.get_paper(pid).card.get("meta",{})
            if meta.get("local_path"): continue
            pdf = project.papers_dir / (pid + ".pdf")
            if pdf.exists(): registered.add(pdf.resolve())
            origin=(project.folder/meta["origin_path"]).resolve() if meta.get("origin_path") else None
            display = origin if origin and origin.is_relative_to(project.folder) and origin.is_file() else pdf
            if origin and origin in registered: continue
            if display.is_file(): registered.add(display.resolve())
            items.append({"title":paper["title"], "paper_id":pid,
                          "path":str(display.relative_to(project.folder)) if display.exists() else "",
                          "kind":"PDF" if pdf.exists() else "文章", "indexed":True})
        import os
        scanned=0
        truncated=False
        for directory, dirs, files in os.walk(project.folder, followlinks=False):
            excluded = {"chats","searches","node_modules","__pycache__"}
            if not include_notes: excluded.add("notes")
            dirs[:] = [d for d in sorted(dirs) if not d.startswith(".") and d not in excluded]
            for name in sorted(files):
                scanned += 1
                if scanned > 10000 or len(items)>=500: truncated=True; break
                path=Path(directory)/name
                if path.suffix.lower() not in (".pdf",".md",".txt"): continue
                real=path.resolve()
                if not real.is_relative_to(project.folder) or real in registered: continue
                items.append({"title":path.stem,"path":str(path.relative_to(project.folder)),
                              "kind":"PDF" if path.suffix.lower()==".pdf" else "笔记" if "notes" in path.relative_to(project.folder).parts else "文章","indexed":False})
            if truncated: break
        return {"project_id":project_id,"folder":str(project.folder),"items":items,"truncated":truncated}

    def open_library_file(self, project_id, relative_path):
        project=self._chat_project(project_id)
        path=(project.folder / relative_path).resolve()
        if not path.is_relative_to(project.folder) or not path.is_file():
            raise ValueError("文件不在当前项目内")
        if path.stat().st_size > 30*1024*1024: raise ValueError("文件超过 30 MB")
        if path.suffix.lower()==".pdf":
            data=path.read_bytes()
            version='sha256:'+hashlib.sha256(data).hexdigest()
            for pid,bundle in project.store._bundles.items():
                card=bundle['card']
                if card.get('provider')=='module_a_full10' and card.get('source_version')==version:
                    pages=max((project.store.get_evidence(e).get('page',0) for e in bundle['evidence_ids']),default=0)
                    return {**project.store.summary(pid),'pages':pages,'source':'full10','reused':True}
            info=project.store.add_pdf(path.name,data)
            pid=info["paper_id"]
            if path != project.papers_dir/(pid+".pdf"):
                bundle=project.store._bundles[pid]
                bundle["card"].setdefault("meta",{})["origin_path"]=str(path.relative_to(project.folder))
                cache=project.papers_dir/(pid+".json")
                data=json.loads(cache.read_text(encoding="utf-8"));data["bundle"]["card"]=bundle["card"]
                cache.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
            return info
        if path.suffix.lower() not in (".md",".txt"): raise ValueError("不支持此文件类型")
        text=path.read_text(encoding="utf-8")
        relative = str(path.relative_to(project.folder))
        return project.store.add_local_text(path.stem,text,relative,
                                           "note" if "notes" in path.relative_to(project.folder).parts else "document")

    def context_files(self, project_id):
        data = self.library_files(project_id, include_notes=True)
        for item in data["items"]:
            item["key"] = "path:"+item["path"] if item.get("path") else "paper:"+item["paper_id"]
        return data

    def selected_files(self, project_id, keys):
        if (not isinstance(keys,list) or len(keys)>8 or any(not isinstance(k,str) for k in keys)):
            raise ValueError("每次最多选择 8 个文件或笔记")
        available = {i["key"]:i for i in self.context_files(project_id)["items"]}
        if any(k not in available for k in keys): raise ValueError("所选文件不在当前项目中，可能已移动或删除")
        return [available[k] for k in dict.fromkeys(keys)]

    def context_text(self, project_id, key):
        item = self.selected_files(project_id,[key])[0]
        if item["kind"] == "PDF" or not item.get("path"): raise ValueError("请选择文本文件或笔记")
        project = self._chat_project(project_id)
        path = (project.folder/item["path"]).resolve()
        if not path.is_relative_to(project.folder): raise ValueError("文件不在当前项目内")
        return {**item,"content":path.read_text(encoding="utf-8")[:200000]}

    # ---- 笔记 ---------------------------------------------------------
    def _notes_dir(self) -> Path:
        project = self.active
        if project is None:
            raise ValueError("先新建或选择一个项目")
        return project.notes_dir

    def notes(self) -> list[dict]:
        out = []
        for path in sorted(self._notes_dir().glob("*.md")):
            out.append({"name": path.stem,
                        "updated": time.strftime("%Y-%m-%d %H:%M",
                                                 time.localtime(path.stat().st_mtime)),
                        "size": path.stat().st_size})
        return out

    def read_note(self, name: str) -> str:
        path = self._notes_dir() / f"{_safe(name)}.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def save_note(self, name: str, content: str) -> dict:
        name = _safe(name)
        path = self._notes_dir() / f"{name}.md"
        path.write_text(content or "", encoding="utf-8")
        return {"name": name, "updated": time.strftime("%Y-%m-%d %H:%M")}

    def delete_note(self, name: str) -> None:
        path = self._notes_dir() / f"{_safe(name)}.md"
        path.unlink(missing_ok=True)


# ----------------------------------------------------------------------
def list_dirs(path: str | None, home: Path) -> dict:
    """给前端一个只列文件夹的浏览接口。"""
    root = Path(path).expanduser().resolve() if path else home.resolve()
    if not root.is_dir():
        root = home.resolve()
    dirs = []
    try:
        for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if child.name.startswith("."):
                continue
            try:
                if child.is_dir():
                    dirs.append({"name": child.name, "path": str(child)})
            except OSError:
                continue
            if len(dirs) >= 200:
                break
    except PermissionError:
        pass
    return {"path": str(root), "parent": str(root.parent) if root.parent != root else None,
            "dirs": dirs}
