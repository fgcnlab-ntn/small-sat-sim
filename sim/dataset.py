from .coordinate import Coordinate
import datetime
import pandas as pd
import numpy as np
import abc
import os.path as path


_COLUMN_ALIASES = {
    "time": ("time", "time_sec"),
    "satid": ("satid", "node_id", "sat_id"),
    "gsid": ("gsid", "gs_id", "node_id"),
    "x_eci": ("x_eci", "x_eci_m"),
    "y_eci": ("y_eci", "y_eci_m"),
    "z_eci": ("z_eci", "z_eci_m"),
    "vx_eci": ("vx_eci", "vx_eci_mps"),
    "vy_eci": ("vy_eci", "vy_eci_mps"),
    "vz_eci": ("vz_eci", "vz_eci_mps"),
    "x_ecef": ("x_ecef", "x_ecef_m"),
    "y_ecef": ("y_ecef", "y_ecef_m"),
    "z_ecef": ("z_ecef", "z_ecef_m"),
    "vx_ecef": ("vx_ecef", "vx_ecef_mps"),
    "vy_ecef": ("vy_ecef", "vy_ecef_mps"),
    "vz_ecef": ("vz_ecef", "vz_ecef_mps"),
}


def _normalize_columns(df: pd.DataFrame, identifier: str, step: int) -> pd.DataFrame:
    """Convert both the legacy CSV schema and data/* schema to one schema."""
    if step <= 0:
        raise ValueError("step must be greater than zero")

    rename = {}
    required = ("time", identifier, "x_eci", "y_eci", "z_eci", "x_ecef", "y_ecef", "z_ecef")
    targets = (
        "time", identifier,
        "x_eci", "y_eci", "z_eci", "vx_eci", "vy_eci", "vz_eci",
        "x_ecef", "y_ecef", "z_ecef", "vx_ecef", "vy_ecef", "vz_ecef",
    )
    for target in targets:
        if target in df.columns:
            continue
        for source in _COLUMN_ALIASES.get(target, (target,)):
            if source in df.columns:
                rename[source] = target
                break

    df = df.rename(columns=rename).copy()
    missing = [column for column in required if column not in df.columns]
    if missing:
        raise ValueError(f"Dataset is missing required columns: {', '.join(missing)}")

    # The new files store elapsed seconds, whereas the original format stores
    # the simulation time index used by get_position()/get_velocity().
    if "time_sec" in rename:
        time_index = df["time"] / step
        if not np.all(np.isclose(time_index, np.round(time_index))):
            raise ValueError("time_sec values must be divisible by step")
        df["time"] = np.round(time_index).astype(np.int64)

    return df


class Dataset(metaclass=abc.ABCMeta):
    def __init__(self, obj_count, start: datetime.datetime, step: int = 1, identifier="satid"):
        self.obj_count = obj_count
        self.start: datetime.datetime = start
        self.step = step
        self.identifier = identifier

    def get_count(self):
        return self.obj_count

    @abc.abstractmethod
    def get_position(self, id, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        return NotImplemented

    @abc.abstractmethod
    def get_velocity(self, id, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        return NotImplemented

    @abc.abstractmethod
    def get_all_position(self, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        return NotImplemented


class CSVDataset(Dataset):
    def __init__(self, filename, obj_count, start: datetime.datetime, step: int = 1, identifier="satid"):
        super().__init__(obj_count, start, step, identifier)

        df = _normalize_columns(pd.read_csv(filename), identifier, step)

        if "vx_eci" in df.columns:
            self.eci_dict = dict(
                zip(
                    zip(df["time"], df[identifier]),
                    zip(zip(df["x_eci"], df["y_eci"], df["z_eci"]), zip(df["vx_eci"], df["vy_eci"], df["vz_eci"])),
                )
            )
            self.ecef_dict = dict(
                zip(
                    zip(df["time"], df[identifier]),
                    zip(
                        zip(df["x_ecef"], df["y_ecef"], df["z_ecef"]), zip(df["vx_ecef"], df["vy_ecef"], df["vz_ecef"])
                    ),
                )
            )
        else:
            self.eci_dict = dict(zip(zip(df["time"], df[identifier]), zip(df["x_eci"], df["y_eci"], df["z_eci"])))
            self.ecef_dict = dict(
                zip(zip(df["time"], df[identifier]), zip(df["x_ecef"], df["y_ecef"], df["z_ecef"]))
            )

        self.df = df

    def get_position(self, id, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        diff = time - self.start
        t = int(diff.total_seconds() / self.step)
        key = (t, id)
        if coordinate is Coordinate.ECI and key in self.eci_dict:
            coord = self.eci_dict[key]
        elif coordinate is Coordinate.ECEF and key in self.ecef_dict:
            coord = self.ecef_dict[key]
        else:
            raise ValueError(f"{key} not in {coordinate} dataset")

        return np.asarray(coord[0] if "vx_eci" in self.df.columns else coord)

    def get_velocity(self, id, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        diff = time - self.start
        t = int(diff.total_seconds() / self.step)
        key = (t, id)
        if "vx_eci" not in self.df.columns:
            raise ValueError("Velocity is not available in this dataset")

        if coordinate is Coordinate.ECI and key in self.eci_dict:
            coord = self.eci_dict[key][1]
        elif coordinate is Coordinate.ECEF and key in self.ecef_dict:
            coord = self.ecef_dict[key][1]
        else:
            raise ValueError(f"{key} not in {coordinate} dataset")

        return np.asarray(coord)

    def get_all_position(self, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        diff = time - self.start
        t = int(diff.total_seconds() / self.step)

        df = self.df[self.df["time"] == t].sort_values(by=self.identifier)

        if coordinate is Coordinate.ECI:
            coords = df[["x_eci", "y_eci", "z_eci"]].to_numpy()
        elif coordinate is Coordinate.ECEF:
            coords = df[["x_ecef", "y_ecef", "z_ecef"]].to_numpy()
        else:
            raise ValueError(f"{coordinate} is not supported by dataset")

        return coords


class FolderDataset(Dataset):
    def __init__(self, filename, obj_count, start: datetime.datetime, step: int = 1, identifier="satid"):
        super().__init__(obj_count, start, step, identifier)

        self.folder = filename

        self.df = {}
        self.eci_dict = {}
        self.ecef_dict = {}

        self.cache_size = 5

        self.load_df(0)

    def load_df(self, t: int):
        if t not in self.df:
            identifier = self.identifier
            df = _normalize_columns(pd.read_csv(path.join(self.folder, f"{t}.csv")), identifier, self.step)

            if "vx_eci" in df.columns:
                eci_dict = dict(
                    zip(
                        df[identifier],
                        zip(zip(df["x_eci"], df["y_eci"], df["z_eci"]), zip(df["vx_eci"], df["vy_eci"], df["vz_eci"])),
                    )
                )
                ecef_dict = dict(
                    zip(
                        df[identifier],
                        zip(
                            zip(df["x_ecef"], df["y_ecef"], df["z_ecef"]),
                            zip(df["vx_ecef"], df["vy_ecef"], df["vz_ecef"]),
                        ),
                    )
                )
            else:
                eci_dict = dict(zip(df[identifier], zip(df["x_eci"], df["y_eci"], df["z_eci"])))
                ecef_dict = dict(zip(df[identifier], zip(df["x_ecef"], df["y_ecef"], df["z_ecef"])))

            self.df[t] = df
            self.eci_dict[t] = eci_dict
            self.ecef_dict[t] = ecef_dict

            # print(f"df (t={t}) attached")

            if len(self.df) > self.cache_size:
                dt = max(self.df.keys(), key=lambda v: abs(v - t))

                del self.df[dt]
                del self.eci_dict[dt]
                del self.ecef_dict[dt]

                # print(f"df (t={dt}) detached")

    def get_position(self, id, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        diff = time - self.start
        t = int(diff.total_seconds() / self.step)
        key = (t, id)

        self.load_df(t)

        if coordinate is Coordinate.ECI and t in self.eci_dict:
            coord = self.eci_dict[t][id]
        elif coordinate is Coordinate.ECEF and t in self.ecef_dict:
            coord = self.ecef_dict[t][id]
        else:
            raise ValueError(f"{key} not in {coordinate} dataset")

        return np.asarray(coord[0] if "vx_eci" in self.df[t].columns else coord)

    def get_velocity(self, id, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        diff = time - self.start
        t = int(diff.total_seconds() / self.step)
        key = (t, id)

        self.load_df(t)

        if "vx_eci" not in self.df[t].columns:
            raise ValueError("Velocity is not available in this dataset")

        if coordinate is Coordinate.ECI and t in self.eci_dict:
            coord = self.eci_dict[t][id][1]
        elif coordinate is Coordinate.ECEF and t in self.ecef_dict:
            coord = self.ecef_dict[t][id][1]
        else:
            raise ValueError(f"{key} not in {coordinate} dataset")

        return np.asarray(coord)

    def get_all_position(self, time: datetime.datetime, coordinate: Coordinate = Coordinate.ECI):
        diff = time - self.start
        t = int(diff.total_seconds() / self.step)

        self.load_df(t)

        df = self.df[t].sort_values(by=self.identifier)

        if coordinate is Coordinate.ECI:
            coords = df[["x_eci", "y_eci", "z_eci"]].to_numpy()
        elif coordinate is Coordinate.ECEF:
            coords = df[["x_ecef", "y_ecef", "z_ecef"]].to_numpy()
        else:
            raise ValueError(f"{coordinate} is not supported by dataset")

        return coords


def build_dataset(filename, *args, **kwargs) -> Dataset:
    if path.isfile(filename):
        return CSVDataset(filename, *args, **kwargs)
    elif path.isdir(filename):
        return FolderDataset(filename, *args, **kwargs)

    raise ValueError(f"Dataset file/folder {filename} not found.")
