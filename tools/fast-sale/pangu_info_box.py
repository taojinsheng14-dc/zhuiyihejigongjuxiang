"""Read-only Pangu observation viewer. Never sends game input or requests elevation."""
import argparse
import json
from pathlib import Path
from datetime import datetime
import tkinter as tk
from tkinter import ttk


def observation_is_fresh(stamp, now=None):
    if not stamp:
        return False
    try:
        value = datetime.fromisoformat(stamp)
        age = ((now or datetime.now(value.tzinfo)) - value).total_seconds()
        return 0 <= age <= 3
    except (ValueError, TypeError):
        return False


def load_observation(directory):
    paths = [directory / 'pangu-active-object-samples.json',
             directory / 'pangu-new-zone-actors.json']
    available = [p for p in paths if p.exists()]
    if not available:
        return None, [], '尚无本机采样'
    path = max(available, key=lambda p: p.stat().st_mtime)
    data = json.loads(path.read_text(encoding='utf8'))
    if not data.get('read_ok'):
        return None, [], '读取失败：' + str(data.get('error', '未知'))
    samples = data.get('samples', [])
    if samples:
        stamp, actors = samples[-1]['time'], samples[-1]['actors']
    else:
        stamp, actors = data.get('sampled_at'), data.get('nearby_actor_candidates', [])
    normalized = []
    for a in actors:
        name = a.get('name', a.get('name_candidate', ''))
        if not name:
            continue
        normalized.append(dict(name=name, cls=a.get('cls', a.get('class', '')),
                               xy=a.get('xy', a.get('position', [])),
                               hp=a.get('hp', a.get('hp_candidate')),
                               mp=a.get('mp', a.get('mp_candidate'))))
    if samples and not any(a['cls'] == 'THumActor' for a in normalized):
        return None, [], '采集仍在运行，但未读到角色对象。等待重新定位，附近怪物未知。'
    return dict(pid=data.get('pid'), path=data.get('path'), stamp=stamp), normalized, ''


def merge_catalog(catalog, actors, stamp, server):
    """Store observed named monster candidates, not authoritative current actors."""
    result = dict(catalog)
    for actor in actors:
        cls, name = actor['cls'], actor['name']
        if 'Mon' not in cls or cls in ('THumActor', 'THeroActor', 'TNpcActor'):
            continue
        key = json.dumps([server, cls, name], ensure_ascii=False)
        row = dict(result.get(key, dict(server=server, name=name, cls=cls,
                                       first_seen=stamp)))
        row['last_seen'] = max(stamp or '', row.get('last_seen') or '')
        row['evidence'] = '内存对象候选；未验证当前场景归属/存活'
        result[key] = row
    return result


class InfoBox:
    def __init__(self, root, directory, server):
        self.root, self.directory, self.server = root, directory, server
        self.catalog_path = directory / '盘古信息工具箱' / '怪物记录.json'
        self.catalog = {}
        if self.catalog_path.exists():
            self.catalog = json.loads(self.catalog_path.read_text(encoding='utf8'))
        root.title('盘古信息工具箱 · 只读')
        root.geometry('1000x650')
        self.status = tk.StringVar(value='等待读取')
        ttk.Label(root, textvariable=self.status, wraplength=960).pack(fill='x', padx=10, pady=10)
        ttk.Label(root, text='实验数据浏览器，尚未接入实时采集。当前血量、死亡、在线状态均未知；不控制游戏。').pack(fill='x', padx=10)
        book = ttk.Notebook(root)
        book.pack(fill='both', expand=True, padx=10, pady=10)
        self.tables = []
        for label, columns in [('新鲜对象候选（非当前场景确认）', ('名称', '类型', '坐标', '当前血量', '当前蓝量')),
                               ('本服怪物记录（候选）', ('名称', '类型', '首次观察', '最后观察', '证据'))]:
            frame = ttk.Frame(book)
            book.add(frame, text=label)
            table = ttk.Treeview(frame, columns=columns, show='headings')
            for c in columns:
                table.heading(c, text=c)
                table.column(c, width=170)
            scroll = ttk.Scrollbar(frame, orient='vertical', command=table.yview)
            table.configure(yscrollcommand=scroll.set)
            scroll.pack(side='right', fill='y')
            table.pack(fill='both', expand=True)
            self.tables.append(table)
        self.refresh()

    def refresh(self):
        try:
            meta, actors, error = load_observation(self.directory)
            for table in self.tables:
                table.delete(*table.get_children())
            if meta:
                stamp = meta['stamp']
                fresh = observation_is_fresh(stamp)
                self.status.set(f"本服：{self.server} | PID：{meta['pid']} | 采样：{stamp} | "
                                + ('新鲜对象采样，仍需验证场景归属' if fresh else '采样已过期，不代表实时状态')
                                + ' | 角色/死亡/在线：未完成权威字段验证')
                if fresh:
                    for a in actors:
                        self.tables[0].insert('', 'end', values=(a['name'], a['cls'], str(a['xy']), '未知', '未知'))
                merged = merge_catalog(self.catalog, actors, stamp, self.server)
                if merged != self.catalog:
                    self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
                    temp = self.catalog_path.with_suffix('.tmp')
                    temp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding='utf8')
                    temp.replace(self.catalog_path)
                    self.catalog = merged
            else:
                self.status.set(error)
            for row in sorted(self.catalog.values(), key=lambda a: (a['server'], a['name'])):
                if row['server'] == self.server:
                    self.tables[1].insert('', 'end', values=tuple(row[k] for k in ('name', 'cls', 'first_seen', 'last_seen', 'evidence')))
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.status.set('采样/记录读取异常：' + str(error))
        self.root.after(1000, self.refresh)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, default=Path(__file__).resolve().parents[2] / 'outputs')
    parser.add_argument('--server', default='盘古复古')
    args = parser.parse_args()
    root = tk.Tk()
    InfoBox(root, args.data, args.server)
    root.mainloop()


if __name__ == '__main__':
    main()
