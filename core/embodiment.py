"""Read-only desktop embodiment status, safe to consume outside the Qt thread."""

from dataclasses import dataclass


@dataclass(frozen=True)
class EmbodimentStatus:
    subject: str = "Black Prince"
    phase: str = "disabled"
    reason: str = ""
    loaded: bool = False
    renderer_active: bool = False
    portrait_visible: bool = False
    load_attempts: int = 0
    retry_seconds: float | None = None
    pressure: str | None = None
    available_mib: float | None = None
    commit_headroom_mib: float | None = None
    mode: str = "none"
    asset_variant: str | None = None
    movement: str = ""

    def describe(self):
        from core.assistant_identity import assistant_name
        assistant = assistant_name()
        if self.phase == "disabled":
            return f"Black Prince is disabled in this {assistant} session. Launch with --avatar to enable her."
        movement = f" {self.movement}" if self.movement else ""
        if self.phase == "active":
            detail = f" {self.reason}" if self.reason else ""
            label = {"live_3d": "live 3D", "static_3d": "static 3D"}.get(self.mode, "3D")
            variant = f" The renderer is using the {self.asset_variant} asset." if self.asset_variant else ""
            return f"{self.subject} is loaded and the {label} renderer is active.{variant}{detail}{movement}"
        if self.phase == "hidden":
            return f"{self.subject} is hidden. Use Show or hide companion in chat to bring her back.{movement}"
        if self.phase == "loading":
            return f"{self.subject} is loading. The 3D renderer has started initialization.{movement}"
        return (
            f"{self.subject}’s 3D renderer is {self.phase}. {self.reason}"
            + (" Her low-memory portrait is visible." if self.portrait_visible else "")
            + (f" {assistant} checks every {self.retry_seconds:g} seconds and will restore 3D when admitted."
               if self.retry_seconds is not None else "")
            + movement
        ).strip()
