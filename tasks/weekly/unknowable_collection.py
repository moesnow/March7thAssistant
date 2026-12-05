"""庸众集的六关编排；区域内行动复用不可知域任务。"""

from tasks.weekly import unknowable as domain, unknowable_ui as ui


class CollectionRun:
    def __init__(self, owner):
        self.owner = owner

    def _read_home(self, frame):
        owner = self.owner
        previous = None
        with owner._operation(20):
            while True:
                owner._check()
                cards = frame.collection_cards if frame.page == 'home' and frame.home_mode == '庸众集' else ()
                if (len(cards) == len(ui.COLLECTION_LEVELS) and all(card.completed is not None for card in cards)):
                    done = {card.name for card in cards if card.completed}
                    if owner.collection_done <= done and done == previous:
                        owner.collection_done = done
                        owner.completed = len(done)
                        domain.publish_progress(unknowable_mode='庸众集', unknowable_completed=owner.completed,
                                                unknowable_collection_done=[name for name in ui.COLLECTION_LEVELS if name in done])
                        return frame
                    previous = done if owner.collection_done <= done else None
                else:
                    previous = None
                owner._sleep(.4)
                frame = owner._observe()

    def _bind(self, frame, name):
        owner = self.owner
        frame = owner._wait(lambda f: f.page in ('setup', 'resume') and f.collection_level == name
                            and f.selected_tendency in ui.TENDENCIES, 10, frame=frame)
        owner.collection_current = name
        owner.tendency = frame.selected_tendency
        domain.publish_progress(unknowable_collection_level=name)
        domain.log.info(f'庸众集：{name}；本局演算倾向「{owner.tendency}」')
        return frame

    def _open_card(self, frame, name):
        owner = self.owner
        return owner._action(
            frame, lambda f: label.point if f.page == 'home' and f.home_mode == '庸众集'
            and (label := f.find(name, area=(280, 300, 1780, 1030))) else None,
            lambda f: f.page in ('setup', 'resume') and f.collection_level == name,
            f'未能打开庸众集关卡「{name}」', seconds=20, attempts=2, receipt_seconds=8)

    def _resume(self, frame, name):
        owner = self.owner
        frame = self._bind(frame, name)
        return owner._action(
            frame, lambda f: label.point if f.page == 'resume' and f.collection_level == name
            and (label := f.find('继续进度', area=(1400, 900, 1910, 1040))) else None,
            lambda f: f.page in ('field', 'battle', 'scepter', 'component', 'curio', 'event', 'close'),
            f'未能继续庸众集关卡「{name}」', seconds=45, attempts=2, receipt_seconds=18)

    def enter(self, *, resume_only=False):
        owner = self.owner
        frame = owner._observe()
        if frame.page == 'resume' and frame.collection_level and (
                owner.collection_current is None or frame.collection_level == owner.collection_current):
            return self._resume(frame, frame.collection_level)
        if frame.page in ('setup', 'resume', 'tendency'):
            owner._key('esc')
            frame = owner._wait(lambda f: f.page == 'home', 15)
        frame = owner._open_home(frame)
        if frame.page == 'home' and frame.home_mode != '庸众集':
            frame = owner._ensure_tomb_unlocked(frame, resume_only=resume_only, wait_for_tomb=True)
        if frame.page == 'home' and frame.home_mode == '分形档案':
            frame = owner._text_action(frame, '庸众集', lambda f: f.page == 'home' and f.home_mode == '庸众集',
                                       '未能切换到庸众集', area=(1550, 860, 1910, 1040), contains=True, seconds=20)
        frame = self._read_home(frame)
        if resume_only:
            # 暂离后只寻找已有存档，不能因未读到继续按钮而启动新对局。
            names = (owner.collection_current,) if owner.collection_current else ui.COLLECTION_LEVELS
            with owner._operation(150):
                for name in names:
                    frame = self._open_card(frame, name)
                    if frame.page == 'resume':
                        return self._resume(frame, name)
                    owner._key('esc')
                    frame = owner._wait(lambda f: f.page == 'home' and f.home_mode == '庸众集', 15)
            raise domain.UnknowableError('未找到可继续的庸众集存档，已保留当前页面，未新开关卡')
        target = next((card for card in frame.collection_cards if not card.completed), None)
        if target is None:
            return frame
        owner.collection_current = target.name
        frame = self._open_card(frame, target.name)
        if frame.page == 'resume':
            return self._resume(frame, target.name)
        frame = owner._configure_tendency(frame)
        frame = self._bind(frame, target.name)
        frame = owner._choose_team(frame)
        return owner._action(
            frame, lambda f: label.point if f.page == 'setup' and f.collection_level == target.name
            and not f.team_panel and f.team_size > 0
            and (label := f.find('启动「模拟宇宙」', area=(1400, 900, 1910, 1040))) else None,
            lambda f: f.page in ('scepter', 'component', 'curio', 'field', 'event', 'close', 'domain_tutorial'),
            f'庸众集「{target.name}」启动后未确认进场', seconds=45, attempts=2, receipt_seconds=18)

    def _defeated(self):
        owner = self.owner
        if owner.defeats > owner.collection_last_defeat:
            owner.collection_defeat_streak += owner.defeats-owner.collection_last_defeat
            owner.collection_last_defeat = owner.defeats
        domain.publish_progress(unknowable_collection_defeat_streak=owner.collection_defeat_streak)
        if owner.preserve_run and owner.collection_defeat_streak >= 2:
            raise owner._terminal('庸众集已连续两次战斗失败，当前阵容未能通过关卡。开发验收已停止，'
                                  '已返回主界面并保留已通关关卡，请用户判断是否调整阵容后继续',
                                  domain.UnknowableReviewRequired)
        owner._check()
        domain.log.warning(f'庸众集本次连续战败 {owner.collection_defeat_streak} 次，将重新挑战最前面未通关的关卡')
        owner._reset_match()

    def _verify_victory(self):
        owner = self.owner
        with owner._operation(30):
            while True:
                frame = self._read_home(owner._observe())
                if owner.collection_current is None or owner.collection_current in owner.collection_done:
                    return frame
                # 战斗胜利和主页打勾之间可能有迟到的转场回执，等待期间不重开。
                owner._sleep(.6)

    def start(self, *, resume=False):
        owner = self.owner
        if domain.get_control_backend(domain.cfg) not in ('local', 'cloud') or domain.get_ui_profile(domain.cfg).name != 'pc_1080':
            raise domain.UnknowableUnavailable('不可知域需要 PC 游戏画面，请使用 Windows 本地客户端或云游戏的 PC 界面')
        minutes = owner._time_limit()
        max_restarts = int(domain.cfg.get_value('unknowable_max_restarts', 3))
        if not 1 <= owner.team_number <= 19 or max_restarts < 0:
            raise ValueError('不可知域预设队伍须为 1–19，最大重开次数不能小于 0')
        owner.match_minutes = minutes
        owner._start_match_timer()
        domain.log.hr('开始模拟宇宙·不可知域：庸众集', 0)
        domain.log.info(f'按顺序挑战六个关卡，跳过已打勾的关卡；演算倾向：{owner.configured_tendency}；'
                        '保留各关初始构筑，不应用分形档案的难题和次数配置')
        domain.log.info('不可知域单局时限：不限' if minutes == 0 else f'不可知域单局时限：{minutes:g} 分钟，每局重新计时')
        needs_entry = not resume
        try:
            if resume:
                frame = owner._observe()
                if (not owner.goal_won and not owner.battle_lost
                        and frame.page in ('home', 'setup', 'resume', 'tendency', 'expansion')):
                    needs_entry = True
            while True:
                owner._check()
                try:
                    if needs_entry:
                        frame = owner._observe()
                        if frame.page not in ('field', 'battle', 'scepter', 'component', 'curio', 'event', 'close', 'exit', 'defeat'):
                            frame = self.enter()
                            if frame.page == 'home' and len(owner.collection_done) == len(ui.COLLECTION_LEVELS):
                                break
                        elif frame.page == 'field' and owner.collection_current is None:
                            owner.stage = frame.stage
                            owner._reenter_area(frame, reason='暂离并继续原进度，以确认当前庸众集关卡及本局倾向')
                        needs_entry = False
                    elif owner.collection_current is None:
                        frame = owner._observe()
                        if frame.page == 'field':
                            owner.stage = frame.stage
                            owner._reenter_area(frame, reason='确认当前庸众集关卡及本局倾向')
                    owner._run_one()
                    if owner.battle_lost:
                        self._defeated()
                        needs_entry = True
                        continue
                    if not owner.goal_won:
                        raise domain.UnknowableError('本关尚未确认最终首领胜利，不能标记通关')
                    self._verify_victory()
                    owner.collection_defeat_streak = 0
                    domain.log.info(f'庸众集已确认 {owner.completed}/{len(ui.COLLECTION_LEVELS)} 关打勾')
                    if owner.completed == len(ui.COLLECTION_LEVELS):
                        break
                    owner._reset_match()
                    needs_entry = True
                except (domain.UnknowableStoryRequired, domain.UnknowableTombLocked,
                        domain.UnknowableReviewRequired, domain.UnknowableTimeout,
                        domain.GameWindowLost, domain.InputInterrupted):
                    raise
                except Exception as exc:
                    owner._release()
                    if owner.battle_lost or owner.goal_won:
                        kind = domain.UnknowableReviewRequired if owner.preserve_run else domain.UnknowableUnavailable
                        raise owner._terminal(f'本关胜负已确认，返回主页或通关勾选复核尚未完成：{exc}，'
                                              '保留已确认结果，不重复开局', kind) from exc
                    if owner.preserve_run:
                        raise owner._terminal(exc, domain.UnknowableReviewRequired) from exc
                    if owner.restarts >= max_restarts:
                        raise owner._terminal(f'已用完 {max_restarts} 次异常重开：{exc}') from exc
                    domain.log.warning(f'庸众集当前对局无法继续，准备结算后重开：{exc}')
                    try:
                        owner._restart()
                    except (domain.UnknowableUnavailable, domain.GameWindowLost, domain.InputInterrupted):
                        raise
                    except Exception as error:
                        raise owner._terminal(f'庸众集未能安全结算并重开：{error}') from error
                    if owner.battle_lost:
                        self._defeated()
                        needs_entry = True
                    else:
                        owner.restarts += 1
                        needs_entry = False
            domain.publish_progress(unknowable_outcome='collection_complete', unknowable_completed=owner.completed,
                                    unknowable_collection_done=list(ui.COLLECTION_LEVELS))
            domain.log.info('庸众集六个关卡均已确认打勾，任务完成')
            return True
        except domain.UnknowableStoryRequired as exc:
            raise owner._terminal(exc, domain.UnknowableStoryRequired) from exc
        except domain.UnknowableTombLocked as exc:
            raise owner._terminal(exc, domain.UnknowableTombLocked) from exc
        except domain.UnknowableTimeout as exc:
            raise owner._terminal(exc, domain.UnknowableTimeout) from exc
        finally:
            owner._release()
