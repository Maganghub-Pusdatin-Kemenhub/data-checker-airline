from dataclasses import dataclass

LABEL_VALID = "Valid"
LABEL_WARNING = "Warning"
LABEL_INVALID = "Invalid"
LABEL_DUPLICATE = "Duplicate"


@dataclass
class Finding:
    title: str
    detail: str
    status: str
    airline: str
    route: str

    def as_dict(self):
        return {
            "title": self.title,
            "detail": self.detail,
            "status": self.status,
            "airline": self.airline,
            "route": self.route,
        }
