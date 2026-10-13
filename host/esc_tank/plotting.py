"""matplotlib figures for the scripts and the CLI (``pip install esc_tank[plot]``).

All functions return the Figure and optionally save it; pyplot is imported lazily so the
caller can pick a backend first (``matplotlib.use("Agg")`` for headless runs).
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from matplotlib.figure import Figure

    from .device import Wave

# palette: categorical slots in fixed order, a blue sequential ramp, blue<->red diverging
CATEGORICAL = ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948")
SEQ_BLUE = ("#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6",
            "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b")
INK = "#0b0b0b"
INK2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
SURFACE = "#fcfcfb"
DIV_NEG, DIV_MID, DIV_POS = "#2a78d6", "#f0efec", "#e34948"


def _plt():
    import matplotlib.pyplot as plt

    return plt


def _style(ax: Any) -> None:
    ax.set_facecolor(SURFACE)
    ax.grid(True, which="major", color=GRID, linewidth=0.8)
    ax.grid(True, which="minor", color=GRID, linewidth=0.4, alpha=0.6)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=INK2, labelcolor=INK2)
    ax.xaxis.label.set_color(INK2)
    ax.yaxis.label.set_color(INK2)
    ax.title.set_color(INK)


def series_colors(n: int, ordered: bool) -> list[str]:
    """Colors for ``n`` curves: a sequential ramp if the series are ordered magnitudes
    (e.g. deadtimes), else categorical slots in fixed order."""
    if ordered and n > 1:
        idx = np.linspace(0, len(SEQ_BLUE) - 1, n).round().astype(int)
        return [SEQ_BLUE[i] for i in idx]
    if n > len(CATEGORICAL):
        idx = np.linspace(0, len(SEQ_BLUE) - 1, n).round().astype(int)
        return [SEQ_BLUE[i] for i in idx]
    return list(CATEGORICAL[:n])


def diverging_cmap() -> Any:
    from matplotlib.colors import LinearSegmentedColormap

    return LinearSegmentedColormap.from_list("esc_div", [DIV_NEG, DIV_MID, DIV_POS])


def sequential_cmap() -> Any:
    from matplotlib.colors import LinearSegmentedColormap

    return LinearSegmentedColormap.from_list("esc_seq", ["#cde2fb", *SEQ_BLUE[2:]])


def _col(rows: Sequence[Mapping[str, Any]], key: str) -> np.ndarray:
    out = []
    for r in rows:
        v = r.get(key, math.nan)
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            out.append(math.nan)
    return np.array(out, float)


def _sort_key(v: Any) -> tuple[int, float, str]:
    try:
        return (0, float(v), "")
    except (TypeError, ValueError):
        return (1, 0.0, str(v))


def _group_label(name: str, key: Any) -> str:
    try:
        return f"{name}={float(key):g} ns"
    except (TypeError, ValueError):
        return f"{name}={key}"


def _plain_log_ticks(axis: Any) -> None:
    """Plain numbers (1k-style) instead of 10^x on a log axis."""
    from matplotlib.ticker import FuncFormatter, LogLocator

    def f(v: float, _pos: Any) -> str:
        if v >= 1000:
            return f"{v / 1000:g}k"
        return f"{v:g}"

    axis.set_major_formatter(FuncFormatter(f))
    axis.set_minor_locator(LogLocator(subs=(2, 3, 5)))
    axis.set_minor_formatter(FuncFormatter(f))


def _save(fig: Figure, path: str | Path | None) -> None:
    if path:
        fig.savefig(path, dpi=130, facecolor="white", bbox_inches="tight")


def plot_bode(
    rows: Sequence[Mapping[str, Any]],
    *,
    group_key: str = "dt_hs_set",
    group_label: str = "dt",
    path: str | Path | None = None,
    title: str = "Tank impedance seen by the bridge",
) -> Figure:
    """|Z| (log-log) and impedance phase (= current lag) vs frequency, one curve per group.

    Uses telemetry ``z``/``lag`` (referred to the ideal command). If the scope's
    fundamental-based ``scope_z``/``scope_lag`` exist they are drawn dashed (else the biased
    peak-peak ratio ``scope_z_vpp``, dash-dotted); ``z_act``/``lag_act`` (referred to the
    measured switch node) are drawn dotted.
    """
    plt = _plt()
    fig, (az, ap) = plt.subplots(2, 1, sharex=True, figsize=(8, 6.5), constrained_layout=True)
    groups = [r.get(group_key, "") for r in rows]
    keys = sorted(set(groups), key=_sort_key)
    colors = series_colors(len(keys), ordered=True)
    f = _col(rows, "f")

    def has(k: str) -> bool:
        return bool(np.isfinite(_col(rows, k)).any()) if rows else False

    scope_z = "scope_z" if has("scope_z") else ("scope_z_vpp" if has("scope_z_vpp") else None)
    has_scope_lag = has("scope_lag")
    has_act = has("z_act")
    for key, c in zip(keys, colors):
        m = np.array([g == key for g in groups], bool)
        order = np.argsort(f[m])
        label = _group_label(group_label, key) if len(keys) > 1 else None
        az.plot(f[m][order], _col(rows, "z")[m][order], color=c, lw=2, marker="o", ms=3, label=label)
        ap.plot(f[m][order], _col(rows, "lag")[m][order], color=c, lw=2, marker="o", ms=3, label=label)
        if scope_z:
            az.plot(f[m][order], _col(rows, scope_z)[m][order], color=c, lw=1.5,
                    ls="--" if scope_z == "scope_z" else "-.")
        if has_scope_lag:
            ap.plot(f[m][order], _col(rows, "scope_lag")[m][order], color=c, lw=1.5, ls="--")
        if has_act:
            az.plot(f[m][order], _col(rows, "z_act")[m][order], color=c, lw=1.2, ls=":")
            ap.plot(f[m][order], _col(rows, "lag_act")[m][order], color=c, lw=1.2, ls=":")
    az.set_xscale("log")
    az.set_yscale("log")
    _plain_log_ticks(az.xaxis)
    _plain_log_ticks(az.yaxis)
    z_all = _col(rows, "z")
    ok = np.isfinite(z_all) & np.isfinite(f)
    if ok.any():  # direct label on the minimum (series resonance estimate)
        i = int(np.argmin(np.where(ok, z_all, np.inf)))
        az.set_ylim(bottom=z_all[i] / 1.4)
        az.annotate(f"min {z_all[i]:.3g} ohm @ {f[i] / 1000:.4g} kHz", (f[i], z_all[i]),
                    xytext=(0, -14), textcoords="offset points", ha="center", va="top", fontsize=8, color=INK2)
    az.set_ylabel("|Z| = v1 / i1  [ohm]")
    ap.set_ylabel("phase = current lag  [deg]")
    ap.set_xlabel("switching frequency  [Hz]")
    ap.axhline(0, color=AXIS, lw=1)
    az.set_title(title)
    for ax in (az, ap):
        _style(ax)
    if len(keys) > 1 or scope_z or has_act:
        from matplotlib.lines import Line2D

        handles, labels = az.get_legend_handles_labels()
        if scope_z or has_act:
            handles.append(Line2D([], [], color=INK2, lw=2))
            labels.append("telemetry (ideal command)")
        if scope_z:
            handles.append(Line2D([], [], color=INK2, lw=1.5, ls="--" if scope_z == "scope_z" else "-."))
            labels.append("scope (fundamentals)" if scope_z == "scope_z" else "scope Vpp ratio (biased)")
        if has_act:
            handles.append(Line2D([], [], color=INK2, lw=1.2, ls=":"))
            labels.append("measured switch node")
        az.legend(handles, labels, frameon=False, fontsize=8, labelcolor=INK2, loc="upper center",
                  ncol=min(4, max(1, len(labels))))
    _save(fig, path)
    return fig


def plot_heatmap(
    rows: Sequence[Mapping[str, Any]],
    x_key: str,
    y_key: str,
    z_key: str,
    *,
    ax: Any = None,
    diverging: bool = True,
    log_x: bool = False,
    y_categorical: bool | None = None,
    xlabel: str | None = None,
    ylabel: str | None = None,
    zlabel: str | None = None,
    path: str | Path | None = None,
) -> Figure:
    """Pivot rows on (x, y) setpoints and draw ``z`` as a colored grid.

    ``diverging=True`` centres a blue<->red map on zero (use for signed quantities such as
    ``icomm_r``: negative = ZVS on the rising edge).
    """
    plt = _plt()
    from matplotlib.colors import TwoSlopeNorm

    x, z = _col(rows, x_key), _col(rows, z_key)
    yraw = [r.get(y_key) for r in rows]
    if y_categorical is None:
        categorical = any(_sort_key(v)[0] for v in yraw)
        if not categorical:  # numeric but unevenly spaced -> evenly spaced rows read better
            u = np.unique(_col(rows, y_key)[np.isfinite(_col(rows, y_key))])
            categorical = u.size > 2 and not np.allclose(np.diff(u), np.diff(u)[0], rtol=1e-3)
    else:
        categorical = y_categorical
    ylabels = sorted(set(yraw), key=_sort_key)
    y = np.array([ylabels.index(v) for v in yraw], float) if categorical else _col(rows, y_key)
    xs = np.unique(x[np.isfinite(x)])
    ys = np.unique(y[np.isfinite(y)])
    grid = np.full((len(ys), len(xs)), np.nan)
    for xi, yi, zi in zip(x, y, z):
        if np.isfinite(xi) and np.isfinite(yi):
            grid[np.searchsorted(ys, yi), np.searchsorted(xs, xi)] = zi
    if ax is None:
        fig, ax = plt.subplots(figsize=(8, 4.5), constrained_layout=True)
    else:
        fig = ax.figure
    finite = grid[np.isfinite(grid)]
    if diverging and finite.size:
        lim = max(float(np.max(np.abs(finite))), 1e-9)
        norm = TwoSlopeNorm(vmin=-lim, vcenter=0.0, vmax=lim)
        mesh = ax.pcolormesh(xs, ys, grid, shading="nearest", cmap=diverging_cmap(), norm=norm)
    else:
        mesh = ax.pcolormesh(xs, ys, grid, shading="nearest", cmap=sequential_cmap())
    cb = fig.colorbar(mesh, ax=ax)
    cb.set_label(zlabel or z_key, color=INK2)
    cb.ax.tick_params(colors=INK2)
    if log_x:
        ax.set_xscale("log")
        _plain_log_ticks(ax.xaxis)
    if categorical:
        ax.set_yticks(range(len(ylabels)), [f"{v:g}" if isinstance(v, float) else str(v) for v in ylabels])
    ax.set_xlabel(xlabel or x_key)
    ax.set_ylabel(ylabel or y_key)
    _style(ax)
    ax.grid(False, which="both")
    _save(fig, path)
    return fig


def plot_wave(wave: Wave, *, path: str | Path | None = None, title: str | None = None) -> Figure:
    """Leg currents (valid samples only) and switch-node voltages vs their TRUE sampling
    instants (``pos_deg + dpos``)."""
    plt = _plt()
    fig, (ai, av) = plt.subplots(2, 1, sharex=True, figsize=(8, 6), constrained_layout=True)
    for leg, c in zip("abc", CATEGORICAL):
        key = f"i{leg}"
        if key in wave.columns:
            y = wave.columns[key]
            if wave.raw or np.isfinite(y).any():
                ai.plot(wave.pos(key), y, color=c, lw=2, marker="o", ms=4, label=key)
        vk = f"v{leg}"
        if vk in wave.columns:
            av.plot(wave.pos(vk), wave.columns[vk], color=c, lw=2, label=vk)
    if "vbus" in wave.columns:
        av.plot(wave.pos("vbus"), wave.columns["vbus"], color=MUTED, lw=1.5, ls="--", label="vbus")
    ai.set_ylabel("ADC code" if wave.raw else "leg current [A]  (out of node +)")
    av.set_ylabel("ADC code" if wave.raw else "switch node [V]")
    av.set_xlabel("true sampling instant [deg]  (0 = reference rising edge)")
    ai.axhline(0, color=AXIS, lw=1)
    stale = "  (taken before the last set)" if wave.transient else ""
    ai.set_title(title or f"wave: f={wave.freq:.6g} Hz sweep={wave.sweep}{stale}")
    for ax in (ai, av):
        _style(ax)
        ax.legend(frameon=False, fontsize=8, labelcolor=INK2, loc="upper right")
    _save(fig, path)
    return fig


def plot_step(
    rows: Sequence[Mapping[str, Any]],
    meas_key: str,
    act_key: str = "f",
    *,
    sp_key: str = "ctrl_sp",
    meas_label: str | None = None,
    act_label: str | None = None,
    path: str | Path | None = None,
) -> Figure:
    """Closed-loop step response: measurement + setpoint, and actuator, vs time."""
    plt = _plt()
    fig, (am, aa) = plt.subplots(2, 1, sharex=True, figsize=(8, 6), constrained_layout=True)
    t = _col(rows, "time_s")
    am.plot(t, _col(rows, meas_key), color=CATEGORICAL[0], lw=2, label=meas_key)
    am.plot(t, _col(rows, sp_key), color=MUTED, lw=1.5, ls="--", drawstyle="steps-post", label="setpoint")
    aa.plot(t, _col(rows, act_key), color=CATEGORICAL[1], lw=2, label=act_key)
    am.set_ylabel(meas_label or meas_key)
    aa.set_ylabel(act_label or act_key)
    aa.set_xlabel("time [s]")
    am.set_title("closed-loop step response")
    for ax in (am, aa):
        _style(ax)
    am.legend(frameon=False, fontsize=8, labelcolor=INK2)
    _save(fig, path)
    return fig
