"""Christmas award assets, same 18 CSS pixel dimensions as the Turkey awards."""
from pathlib import Path
from functools import lru_cache
import base64

class SpecialTrophyIds(set):
    """Existing Turkey trophy-ID set plus the independent Christmas awards.

    Passed through the same rendering paths without altering persisted names.
    """
    def __init__(self, turkey=(), tree=(), coal=()):
        super().__init__(turkey)
        self.tree = set(tree)
        self.coal = set(coal)

@lru_cache(maxsize=2)
def _src(kind):
    file = 'christmas_tree_trophy_36px.png' if kind == 'tree' else 'christmas_coal_badge_36px.png'
    return 'data:image/png;base64,' + base64.b64encode((Path(__file__).parent/'assets'/file).read_bytes()).decode('ascii')

def christmas_badge(kind, *, markdown=False):
    alt = 'Christmas Bowl champion' if kind == 'tree' else 'Christmas Bowl last place'
    try:
        src = _src(kind)
    except OSError:
        return '🎄' if kind == 'tree' else '🪨'
    if markdown:
        return f'![{alt}]({src})'
    return (f'<img src="{src}" alt="{alt}" title="{alt}" width="18" height="18" '
            'style="display:inline-block;width:18px;height:18px;min-width:18px;max-width:18px;'
            'vertical-align:-3px;margin-left:2px;object-fit:contain;" />')

def christmas_badges_for(player_id, trophy_ids, *, markdown=False):
    return [christmas_badge(kind, markdown=markdown) for kind in ('tree','coal')
            if player_id in getattr(trophy_ids, kind, set())]
