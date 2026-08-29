from typing import TYPE_CHECKING
import vpython as vp
from .platforms import *
from .logger import *
from .link import LinkType
from vpython import color, vec
import numpy as np
import datetime
import time

if TYPE_CHECKING:
    from simulation import Scenario


class Vobj:
    def __init__(self, logger: "Logger") -> None:
        self.logger = logger
        self.label = None

        if isinstance(self.logger, ObjectLogger):
            if isinstance(self.logger.reference, Satellite):
                c = color.cyan
            elif isinstance(self.logger.reference, GroundStation):
                c = color.green
            else:
                c = color.white

            if self.logger._highlight:
                c = color.red

            self.object = vp.sphere(pos=vec(0, 0, 0), radius=100000, color=c)
            self.label = vp.label(
                pos=vec(0, 0, 0),
                text=f"{self.logger.reference.get_name()}",
                visible=False,
                xoffset=20,
                yoffset=30,
                height=10,
                border=4,
                font="sans",
            )
        elif isinstance(self.logger, RelationLogger):
            c = color.white
            if isinstance(self.logger.reference.peers[0].carrier, Satellite) and isinstance(
                self.logger.reference.peers[1].carrier, Satellite
            ):
                c = color.cyan
                # if self.logger.reference.link_type == LinkType.INTRA_PLANE_LINK:
                #     c = color.orange
                # elif self.logger.reference.link_type == LinkType.INTER_PLANE_LINK:
                #     c = color.magenta
                # elif self.logger.reference.link_type == LinkType.INTER_LAYER_LINK:
                #     c = color.yellow
            elif (
                isinstance(self.logger.reference.peers[0].carrier, Satellite)
                and isinstance(self.logger.reference.peers[1].carrier, GroundStation)
                or isinstance(self.logger.reference.peers[1].carrier, Satellite)
                and isinstance(self.logger.reference.peers[0].carrier, GroundStation)
            ):
                c = color.blue

            if self.logger._highlight:
                c = color.red

            self.object = vp.curve(pos=[vec(0, 0, 0), vec(0, 0, 0)], color=c)

        self.normal_color = c

    def show_label(self):
        self.label.pos = self.object.pos
        if self.label is not None:
            self.label.visible = True

    def hide_label(self):
        if self.label is not None:
            self.label.visible = False

    def update(self, t: datetime.datetime) -> None:
        ts = t.timestamp()
        if isinstance(self.logger, ObjectLogger):
            if ts in self.logger.logs:
                pos = self.logger.logs[ts]
                self.object.pos = vec(pos[1], pos[2], pos[0])

            if self.logger._highlight:
                self.object.color = color.red
        elif isinstance(self.logger, RelationLogger):
            if self.logger.init > t or (self.logger.stop is not None and self.logger.stop <= t):
                self.object.visible = False
            else:
                if self.logger.start == t:
                    self.object.color = self.normal_color
                elif self.logger.start > t:
                    self.object.color = color.yellow

                self.object.visible = True
                if ts in self.logger.reference.peers[0].carrier.logger.logs:
                    pos = self.logger.reference.peers[0].carrier.logger.logs[ts]
                    self.object.modify(0, pos=vec(pos[1], pos[2], pos[0]))
                if ts in self.logger.reference.peers[1].carrier.logger.logs:
                    pos = self.logger.reference.peers[1].carrier.logger.logs[ts]
                    self.object.modify(1, pos=vec(pos[1], pos[2], pos[0]))

                if self.logger._highlight:
                    self.object.modify(0, color=color.red)
                    self.object.modify(1, color=color.red)


class VisTimer:
    def __init__(self, start: datetime.datetime, stop: datetime.datetime, step: int = 1) -> None:
        if start > stop:
            raise

        self.start = start
        self.stop = stop
        self.step = step

        self.index = 0
        self.now = self.start
        self.paused = False

    def __iter__(self):
        return self

    def __next__(self):
        if self.paused:
            return self.now

        now = self.start + datetime.timedelta(seconds=self.step * self.index)

        if now < self.stop:
            self.index += 1
            self.now = now

        return self.now

    def reset(self) -> None:
        self.index = 0
        self.now = self.start

    def next(self) -> bool:
        self.index += 1
        self.now = self.start + datetime.timedelta(seconds=self.step * self.index)
        return self.now < self.stop

    def adjust(self, v: int):
        index = self.index + v
        now = self.start + datetime.timedelta(seconds=self.step * index)

        if now < self.stop:
            self.index += v
            self.now = now

    def freeze(self) -> bool:
        self.paused = True

    def unfreeze(self) -> bool:
        self.paused = False

    def get_time(self) -> datetime.datetime:
        return self.now


class Visualizer:
    def __init__(self, scenario: "Scenario") -> None:
        self.scenario = scenario
        self.earth_radius = 6371 * (10**3)
        self.title = "Simulation"
        self.timer = VisTimer(
            start=self.scenario.timer.start, stop=self.scenario.timer.stop, step=self.scenario.timer.step
        )

        self.stop = False

    def play(self, rate: int = 100) -> None:
        self.scene = vp.canvas(
            title=f"{self.title} (t = 0) ",
            width=800,
            height=600,
            x=0,
            y=0,
            center=vec(0, 0.1, 0),
            background=vec(0, 0, 0),
        )
        self.earth = vp.sphere(pos=vec(0, 0, 0), radius=self.earth_radius, texture=vp.textures.earth, shininess=0)

        def pause(button: vp.button):
            if button.text == "暫停":
                button.text = "播放"
                self.timer.freeze()
            else:
                button.text = "暫停"
                self.timer.unfreeze()

        vp.button(text="暫停", bind=pause)

        def prev(button: vp.button):
            self.timer.adjust(-1)

        vp.button(text="<", bind=prev)

        def next(button: vp.button):
            self.timer.adjust(1)

        vp.button(text=">", bind=next)

        def reset(button: vp.button):
            self.timer.reset()

        vp.button(text="重新播放", bind=reset)

        def exit(button: vp.button):
            self.stop = True

        vp.button(text="X", bind=exit)

        # earth.rotate(origin=vec(0,0,0),axis=vec(0,1,0 ), angle=(2*np.pi/86400)*sampleTime)

        loggers = []
        for man in self.scenario.managers.values():
            for sat in man.get_satellites():
                loggers.append(sat.logger)
            for plat in man.platforms.values():
                loggers.append(plat.logger)
            loggers.extend(man.link_manager.loggers)

        objects = []
        for l in loggers:
            objects.append(Vobj(l))

        for t in self.timer:
            if self.stop:
                break
            vp.rate(rate)

            self.scene.title = f"{self.title} (t = {t}) "

            # print("t", t.hour, t.minute)
            # self.scene.lights[0].direction = vec(1,0,1)

            degree = (((t.hour * 60 + t.minute) / (24 * 60) * 360) + 180) % 360
            self.scene.lights[0].direction = vec(-np.sin(np.deg2rad(degree)), 0, np.cos(np.deg2rad(degree)))
            self.scene.ambient = color.white * 0.8
            for o in objects:
                o.update(t)

            # for o in objects:
            #     if self.scene.mouse.pick == o.object:
            #         o.show_label()
            #     else:
            #         o.hide_label()

            time.sleep(0.05)
