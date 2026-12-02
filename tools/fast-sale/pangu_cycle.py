"""盘古原生挂机换图调度。观察和输入适配器须独立验证，禁止套用合击服内存。"""
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class Phase(str, Enum):
    TOWN = 'town'
    MENU = 'menu'
    ENTERING = 'entering'
    STARTING = 'starting'
    HUNTING = 'hunting'
    RETURNING = 'returning'
    STOPPED = 'stopped'


@dataclass(frozen=True)
class Entrance:
    npc: str
    map_id: str
    entry_label: str
    # None means the menu/price has not been verified. Zero explicitly means free.
    approved_cost: int | None = None
    approved_currency: str = '元宝'
    # Paid entrances default to zero authorization. None explicitly means unlimited.
    entry_limit: int | None = 0


@dataclass(frozen=True)
class Observation:
    sampled_at: float
    binding: str  # adapter verifies PID, creation time, path and character
    status: str  # playing, disconnected, dead, unknown
    map_id: str
    in_town: bool
    panel: str = ''  # empty, npc, inventory, unknown
    items_clear: bool = True
    npc: str = ''
    menu_label: str = ''
    menu_cost: int | None = None
    menu_currency: str = ''
    hunt_enabled: bool | None = None
    experience: int | None = None
    monster_count: int | None = None
    position: tuple[int, int] | None = None
    return_stone_verified: bool = False
    return_stone_slot: int | None = None


@dataclass(frozen=True)
class Action:
    kind: str
    target: str = ''
    reason: str = ''


class Adapter(Protocol):
    def observe(self) -> Observation: ...
    def execute(self, action: Action, observation: Observation) -> None: ...


class Cycle:
    """One observation, at most one input; transitions require later observations.

    XP events are an efficiency proxy, never an exact kill count. Defaults wait
    three minutes with no XP increase AND continuously observed zero monsters.
    Missing evidence never counts as an empty map. No relogin or purchasing.
    """
    def __init__(self, binding: str, entrances: list[Entrance], *,
                 empty_seconds: float = 180, timeout: float = 20,
                 patrol_seconds: float | None = None, patrol_stop_seconds: float = 5,
                 return_slot: int = 2, town_settle_seconds: float = 3):
        if not binding or not entrances or empty_seconds <= 0 or timeout <= 0:
            raise ValueError('缺少已核对的绑定/入口或时间参数无效')
        if len({e.npc for e in entrances}) != len(entrances):
            raise ValueError('NPC入口必须唯一')
        if any(not e.npc or not e.map_id or not e.entry_label or
               (e.approved_cost is not None and e.approved_cost < 0)
               or not e.approved_currency or (e.entry_limit is not None and e.entry_limit < 0)
               for e in entrances):
            raise ValueError('入口缺少地图/完整菜单文字或费用无效')
        if patrol_seconds is not None and patrol_seconds <= 0:
            raise ValueError('找怪计时必须大于零')
        if patrol_stop_seconds <= 0 or return_slot not in (1, 2) or town_settle_seconds < 0:
            raise ValueError('停步、回城快捷栏或土城等待参数无效')
        self.patrol_seconds = patrol_seconds
        self.patrol_stop_seconds = patrol_stop_seconds
        self.return_slot = return_slot
        self.town_settle_seconds = town_settle_seconds
        self.town_ready_at = 0
        self.last_move_at = None
        self.last_position = None
        self.patrol_since = None
        self.binding, self.entrances = binding, entrances
        self.empty_seconds, self.timeout = empty_seconds, timeout
        self.phase, self.index = Phase.TOWN, 0
        self.entry_attempts = [0] * len(entrances)
        self.deadline = None
        self.last_sample = None
        self.last_xp = None
        self.empty_since = None
        self.pause_since = None
        self.reason = ''

    @property
    def entrance(self):
        return self.entrances[self.index]

    def stop(self, reason):
        self.phase, self.reason = Phase.STOPPED, reason
        return Action('stop', reason=reason)

    def transition(self, phase, now):
        self.phase, self.deadline = phase, now + self.timeout

    def step(self, o: Observation, now: float) -> Action:
        if self.phase == Phase.STOPPED:
            return Action('stop', reason=self.reason)
        if o.binding != self.binding:
            return self.stop('角色或客户端绑定变化')
        if o.status != 'playing':
            return self.stop('游戏状态不明确或已离线/死亡；不自动重登')
        if self.phase == Phase.RETURNING and (
                now < self.town_ready_at or o.sampled_at < self.town_ready_at):
            if self.deadline is not None and now > self.deadline:
                return self.stop('回城后未取得过渡期结束后的新采样')
            if o.panel == 'unknown' or not o.items_clear:
                return self.stop('未知面板或物品操作未决')
            return Action('wait', reason='等待回城过渡及新的落点采样')
        if not o.map_id or not 0 <= now - o.sampled_at <= 3:
            return self.stop('地图未知或采样不新鲜')
        if self.last_sample is not None and o.sampled_at <= self.last_sample:
            return self.stop('采样未推进')
        if self.last_sample is not None and o.sampled_at - self.last_sample > 3:
            self.empty_since = None
            self.patrol_since = self.last_position = self.last_move_at = None
        self.last_sample = o.sampled_at
        if o.panel == 'unknown' or not o.items_clear:
            return self.stop('未知面板或物品操作未决')
        if o.panel == 'inventory':
            self.empty_since = None
            self.patrol_since = self.last_position = self.last_move_at = None
            self.pause_since = self.pause_since or now
            return Action('wait', reason='用户操作背包，暂停输入')
        if self.pause_since is not None:
            if self.deadline is not None:
                self.deadline += now - self.pause_since
            self.pause_since = None
        if self.phase != Phase.HUNTING and self.deadline is not None and now > self.deadline:
            return self.stop('操作后未在有限时间内取得状态确认')
        e = self.entrance
        if self.phase == Phase.TOWN:
            if not o.in_town or o.panel:
                return self.stop('启动地点不是已核对土城或面板未关闭')
            if now < self.town_ready_at:
                return Action('wait', reason='等待土城加载')
            self.transition(Phase.MENU, now)
            return Action('open_npc', e.npc)
        if self.phase == Phase.MENU:
            if not o.in_town:
                return self.stop('打开菜单期间地图变化')
            if not o.panel:
                return Action('wait', reason='等待NPC菜单；不重复点击')
            if (o.panel != 'npc' or o.npc != e.npc or
                    o.menu_label != e.entry_label or e.approved_cost is None or
                    o.menu_cost != e.approved_cost or o.menu_currency != e.approved_currency):
                return self.stop('菜单身份、完整入口或已授权费用未核实')
            if (e.approved_cost > 0 and e.entry_limit is not None and
                    self.entry_attempts[self.index] >= e.entry_limit):
                return self.stop('付费入口单次授权已用完或未授权')
            self.entry_attempts[self.index] += 1
            self.transition(Phase.ENTERING, now)
            return Action('enter', e.entry_label)
        if self.phase == Phase.ENTERING:
            if o.in_town:
                return Action('wait', reason='等待入场结果；不重复提交')
            if o.map_id != e.map_id or o.panel:
                return self.stop('入场地图或面板不符')
            self.transition(Phase.STARTING, now)
            if o.hunt_enabled is True:
                return self.start_hunting(o, now)
            if o.hunt_enabled is None:
                return self.stop('无法核实原生挂机开关')
            return Action('enable_native_hunt')
        if self.phase == Phase.STARTING:
            if o.in_town or o.map_id != e.map_id or o.panel:
                return self.stop('开启挂机期间状态变化')
            if o.hunt_enabled is True:
                return self.start_hunting(o, now)
            return Action('wait', reason='等待原生挂机实际开启')
        if self.phase == Phase.HUNTING:
            if o.in_town or o.map_id != e.map_id or o.panel:
                return self.stop('挂机中地图或面板变化')
            if o.hunt_enabled is not True:
                return self.stop('原生挂机已关闭或状态未知')
            if self.patrol_seconds is not None:
                if o.position is None or self.last_position is None:
                    self.patrol_since = self.last_move_at = None
                elif o.position != self.last_position:
                    if self.patrol_since is None:
                        self.patrol_since = o.sampled_at
                    self.last_move_at = o.sampled_at
                elif self.last_move_at is not None and o.sampled_at - self.last_move_at >= self.patrol_stop_seconds:
                    self.patrol_since = self.last_move_at = None
                self.last_position = o.position
                if (self.patrol_since is None or self.last_move_at != o.sampled_at
                        or o.sampled_at - self.patrol_since < self.patrol_seconds):
                    return Action('wait', reason='观察连续找怪跑动')
            else:
                increased = (o.experience is not None and self.last_xp is not None
                             and o.experience > self.last_xp)
                decreased = (o.experience is not None and self.last_xp is not None
                             and o.experience < self.last_xp)
                if decreased:
                    return self.stop('经验计数下降，需核实升级或读取状态')
                known_empty = o.experience is not None and o.monster_count == 0
                self.last_xp = o.experience
                if increased or not known_empty:
                    self.empty_since = None
                elif self.empty_since is None:
                    self.empty_since = now
                if self.empty_since is None or now - self.empty_since < self.empty_seconds:
                    return Action('wait', reason='观察原生挂机；经验事件不等于精确击杀')
            if not o.return_stone_verified or (o.return_stone_slot or 2) != self.return_slot:
                return self.stop(f'未核实快捷栏{self.return_slot}为盟重回城石')
            self.transition(Phase.RETURNING, now)
            self.town_ready_at = now + self.town_settle_seconds
            return Action(f'return_slot_{self.return_slot}')
        if self.phase == Phase.RETURNING:
            if not o.in_town:
                if o.map_id != e.map_id:
                    return self.stop('回城后出现非预期地图')
                return Action('wait', reason='等待土城确认；不重复使用回城石')
            if o.panel:
                return self.stop('回城后面板未关闭')
            self.index = (self.index + 1) % len(self.entrances)
            self.phase, self.deadline, self.empty_since = Phase.TOWN, None, None
            return Action('wait', reason='已确认回城，下一采样选择下一个入口')
        return self.stop('未知调度状态')

    def start_hunting(self, o, now):
        self.phase, self.deadline = Phase.HUNTING, None
        self.last_xp, self.empty_since = o.experience, None
        self.last_position, self.patrol_since, self.last_move_at = o.position, None, None
        return Action('wait', reason='已确认原生挂机开启')


def tick(cycle: Cycle, adapter: Adapter, now: float) -> Action:
    try:
        observation = adapter.observe()
        action = cycle.step(observation, now)
        if action.kind not in ('wait', 'stop'):
            # Adapter must revalidate binding and target immediately before input.
            adapter.execute(action, observation)
        return action
    except Exception:
        cycle.stop('观察或输入失败，结果不明；禁止自动重试')
        raise
