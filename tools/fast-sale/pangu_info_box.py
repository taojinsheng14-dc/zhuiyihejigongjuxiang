"""盘古观察界面与独立视觉换图进程入口。"""
import argparse
import ctypes
import subprocess
import sys
from uuid import uuid4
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
    paths = [directory / 'pangu-player-live.json',
             directory / 'pangu-active-object-samples.json',
             directory / 'pangu-new-zone-actors.json']
    available = [p for p in paths if p.exists()]
    if not available:
        return None, [], '尚无本机采样'
    live = directory / 'pangu-player-live.json'
    # Once enabled, the dedicated stream owns this view, including failures.
    path = live if live in available else max(available, key=lambda p: p.stat().st_mtime)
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
        root.title('盘古信息工具箱')
        root.geometry('1000x650')
        self.status = tk.StringVar(value='等待读取')
        self.position_text = tk.StringVar(value='角色坐标：等待采样')
        ttk.Label(root, textvariable=self.position_text, font=('Microsoft YaHei UI', 16)).pack(fill='x', padx=10, pady=(10, 0))
        ttk.Label(root, textvariable=self.status, wraplength=960).pack(fill='x', padx=10, pady=10)
        ttk.Label(root, text='对象列表为实验采样。换图使用游戏画面，运行中可按 Esc 停止。').pack(fill='x', padx=10)
        controls = ttk.Frame(root)
        controls.pack(fill='x', padx=10, pady=5)
        self.visual_status = tk.StringVar(value='尚未启动换图')
        self.traverse = tk.StringVar(value='60')
        self.idle = tk.StringVar(value='5')
        self.visual_cancel = None
        ttk.Button(controls, text='回城下图一次', command=lambda: self.start_visual(False)).pack(side='left')
        ttk.Button(controls, text='启动换图循环', command=lambda: self.start_visual(True)).pack(side='left')
        ttk.Button(controls, text='从土城接续循环', command=lambda: self.start_visual(True, resume_town=True)).pack(side='left')
        ttk.Button(controls, text='停止换图', command=self.stop_visual).pack(side='left')
        self.board_test_button = ttk.Button(controls, text='板卡左键测试', command=self.open_board_test)
        self.board_test_button.pack(side='left')
        self.board_test_status = tk.StringVar()
        ttk.Label(controls, text='跑动/停步秒数').pack(side='left', padx=(10, 3))
        ttk.Entry(controls, textvariable=self.traverse, width=5).pack(side='left')
        ttk.Entry(controls, textvariable=self.idle, width=5).pack(side='left')
        ttk.Label(root, textvariable=self.visual_status, wraplength=960).pack(fill='x', padx=10)
        ttk.Label(root, textvariable=self.board_test_status, wraplength=960).pack(fill='x', padx=10)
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

    def open_board_test(self):
        import time
        from hardware_mouse import HardwareMouse

        board = HardwareMouse()

        def fire():
            try:
                if ctypes.windll.user32.GetAsyncKeyState(1) & 0x8000:
                    raise RuntimeError('左键当前处于按下状态，测试已取消')
                try:
                    board.press('left')
                    time.sleep(.06)
                    received = bool(ctypes.windll.user32.GetAsyncKeyState(1) & 0x8000)
                finally:
                    board.release('left')
                self.board_test_status.set('Windows 已收到板卡左键' if received
                                       else '板卡已确认指令，Windows 未读到按下状态')
            except (OSError, RuntimeError, ValueError) as error:
                self.board_test_status.set(str(error))
            finally:
                board.close()
                self.board_test_button.state(['!disabled'])

        try:
            board.connect()
        except (OSError, RuntimeError, ValueError) as error:
            board.close()
            self.board_test_status.set(str(error))
            return
        self.board_test_button.state(['disabled'])
        self.board_test_status.set('3 秒后在鼠标当前位置发一次板卡左键')
        self.root.after(3000, fire)

    def start_visual(self, repeat, *, resume_town=False):
        try:
            traverse = float(self.traverse.get()) if repeat else 0
            idle = float(self.idle.get())
            if (repeat and not 1 <= traverse <= 3600) or not 1 <= idle <= 60:
                raise ValueError('跑动或停步时间超出范围')
            assets = self.directory / 'pangu-visual-templates'
            if not all((assets / name).is_file() for name in ('stone.png', 'npc.png', 'menu.png', 'hunt.png')):
                raise ValueError('缺少本机盘古识别模板')
            self.directory.mkdir(parents=True, exist_ok=True)
            cancel = self.directory.resolve() / f'pangu-visual-{uuid4().hex}.stop'
            worker = Path(__file__).with_name('pangu_visual_hunt.py')
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
            user32.GetAncestor.restype = ctypes.c_void_p
            toolbox = user32.GetAncestor(self.root.winfo_id(), 2)
            args = subprocess.list2cmdline([str(worker), '--data', str(self.directory.resolve()),
                                           '--traverse', str(traverse), '--idle', str(idle),
                                           '--cancel', str(cancel), '--toolbox', str(toolbox or 0)]
                                          + (['--resume-town'] if resume_town else []))
            shell = ctypes.windll.shell32
            shell.ShellExecuteW.restype = ctypes.c_ssize_t
            result = shell.ShellExecuteW(None, 'runas', sys.executable, args, None, 0)
            if result <= 32:
                raise OSError(f'启动失败（Windows 返回 {result}）')
            self.visual_cancel = cancel
            self.visual_status.set('已启动换图进程，等待本机核对')
        except (OSError, ValueError) as error:
            self.visual_status.set(str(error))

    def stop_visual(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            if self.visual_cancel is None:
                self.visual_status.set('本窗口没有启动换图；运行中可按 Esc 停止')
                return
            self.visual_cancel.touch()
            self.visual_status.set('已请求停止换图')
        except OSError as error:
            self.visual_status.set(str(error))

    def refresh(self):
        self.position_text.set('角色坐标：未知')
        try:
            status = self.directory / 'pangu-visual-status.json'
            if status.exists():
                state = json.loads(status.read_text(encoding='utf-8'))
                self.visual_status.set(' · '.join(state.values()))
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
                    players = [actor for actor in actors if actor['cls'] == 'THumActor']
                    if len(players) == 1 and len(players[0]['xy']) == 2:
                        player = players[0]
                        x, y = player['xy']
                        sampled = datetime.fromisoformat(stamp).strftime('%H:%M:%S')
                        self.position_text.set(f"{player['name']}  X {x}  Y {y}  ·  {sampled}")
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
