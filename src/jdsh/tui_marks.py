"""Links and packages marked for a shared TUI action.

A marked package is addressed by its ID, so an action also reaches its links that
neither pane lists (finished or disabled ones).
"""


class Marks:
    def __init__(self):
        self.links = set()
        self.packages = set()

    def __bool__(self):
        return bool(self.links or self.packages)

    def clear(self):
        self.links.clear()
        self.packages.clear()

    def toggle_link(self, row):
        if row is not None and row.get("uuid") is not None:
            self.links ^= {row["uuid"]}

    def toggle_package(self, row):
        if row is not None and row.get("packageUUID") is not None:
            self.packages ^= {row["packageUUID"]}

    def covers(self, row):
        return row.get("uuid") in self.links or row.get("packageUUID") in self.packages

    def targets(self, rows):
        """Return (link IDs, package IDs), dropping links a marked package holds."""
        covered = {row.get("uuid") for row in rows if row.get("packageUUID") in self.packages}
        return sorted(self.links - covered), sorted(self.packages)

    def label(self):
        parts = []
        if self.links:
            parts.append(f"{len(self.links)} link(s)")
        if self.packages:
            parts.append(f"{len(self.packages)} package(s)")
        return ", ".join(parts)
