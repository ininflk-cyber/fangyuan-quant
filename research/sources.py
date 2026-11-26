"""Load the versioned teaching engines and their read-only market archives."""
from functools import lru_cache
import hashlib
import importlib.util
from pathlib import Path
import sys

import pandas as pd

HERE = Path(__file__).resolve().parent
LESSONS = HERE / "lessons"
CTA_PATH = LESSONS / "CTA期货策略"
LESSON_PATH = LESSONS / "三策略进阶教学"
sys.path.insert(0, str(CTA_PATH))
import cta
import run_research as old_cta

spec = importlib.util.spec_from_file_location("advanced_lessons", LESSON_PATH / "research.py")
lesson = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = lesson
spec.loader.exec_module(lesson)


def dataset_key(path):
    """Stable historical identifiers, independent of where the repository is cloned."""
    if path.is_relative_to(LESSONS):
        return path.relative_to(LESSONS).as_posix()
    return "quant-workbench/" + path.relative_to(HERE.parent).as_posix()


@lru_cache(maxsize=16)
def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=1)
def market():
    return cta.load_market()


@lru_cache(maxsize=1)
def old_weights():
    return cta.weights_for(market())


@lru_cache(maxsize=1)
def option_inputs():
    return lesson.option_inputs()


@lru_cache(maxsize=1)
def etfs():
    return lesson.etf_data()


@lru_cache(maxsize=3)
def allocation(name):
    return lesson.allocation_weights(etfs()[1], name)


def shared_returns(trend_book, macro_book, option_book, dates):
    """Intersect actual NAV dates first. A skipped market day still affects the next usable NAV."""
    navs = pd.concat([trend_book.nav.rename("趋势"), macro_book.nav.rename("多资产"),
                      option_book.nav.rename("期权")], axis=1).reindex(dates)
    shared = navs.dropna()
    if shared.empty:
        raise ValueError("三个子策略没有共同估值日")
    returns = shared.pct_change(fill_method=None)
    returns.iloc[0] = shared.iloc[0] - 1
    return returns, navs[navs.isna().any(axis=1)]
