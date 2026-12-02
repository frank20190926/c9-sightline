"""Classify cast IDs and explicitly describe what aim data can support."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Ability:
    category: str
    aim_vector_mode: str
    classified: bool = True


_GROUPS = {
    ("placeable", "direct_place"): "alarmbot turret trapwire trademark spycam arc-rose sonic-sensor barrier-orb",
    ("placeable", "projectile_ray"): "cyber-cage nanoswarm razorvine barrier-mesh",
    ("recon", "projectile_ray"): "recon-bolt haunt zero-point owl-drone trailblazer prowler wingman boom-bot stealth-drone",
    ("smoke", "map_or_astral"): "dark-cover sky-smoke stars nebula nebula-dissipate ruse",
    ("smoke", "projectile_ray"): "cloudburst poison-cloud toxic-screen cove cascade high-tide blaze fast-lane contingency",
    ("flash", "projectile_ray"): "paranoia flashpoint flash-drive blindside dizzy curveball guiding-light leer undercut fakeout",
    ("stall", "projectile_ray"): "shear incendiary blast-pack relay-bolt seize shock-bolt slow-orb meddle special-delivery hot-hands aftershock saturate gravnet mosh-pit frag-ment paint-shells fault-line guided-salvo snake-bite",
    ("stall", "map_or_astral"): "nova-pulse gravity-well",
    ("movement", "self_or_instant"): "updraft light-speed rendezvous high-gear tailwind refract",
    ("movement", "projectile_ray"): "gatecrash shrouded-step",
    ("other", "self_or_instant"): "devour pick-me-up storm-surge regrowth double-tap headhunter",
    ("other", "projectile_ray"): "healing-orb stim-beacon",
    ("ultimate", "map_or_astral"): "orbital-strike from-the-shadows armageddon",
    ("ultimate", "direct_place"): "lockdown",
    ("ultimate", "projectile_ray"): "seekers nightfall thrash rolling-thunder steel-garden showstopper annihilation hunter's-fury reckoning",
    ("ultimate", "self_or_instant"): "resurrection tour-de-force dimensional-drift kill-contract convergent-paths neural-theft not-dead-yet viper's-pit null-cmd overdrive",
}
CATALOG = {
    name: Ability(*group) for group, abilities in _GROUPS.items() for name in abilities.split()
}
AIM_MEANING = {
    "direct_place": "Short-range placement direction from the caster.",
    "projectile_ray": "Aim direction only. Projectile landing location is unknown.",
    "map_or_astral": "Cast origin only. Player view cannot locate this ability.",
    "self_or_instant": "Cast origin only.",
}


def classify(ability_id, slot=None):
    known = CATALOG.get(ability_id)
    if known:
        return known
    return Ability("ultimate" if slot == "ULTIMATE" else "other", "self_or_instant", False)
