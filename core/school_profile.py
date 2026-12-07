import yaml
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SchoolProfile:
    school_id: str
    name: str
    address: str
    phone: str
    email: str
    bank_name: str
    account_number: str
    account_title: str
    logo_path: Optional[str] = None
    primary_color: str = '#2563EB'
    header_color: str = '#1E3A5F'
    license_key: str = ''
    # Path to original voucher PDF — used by VoucherTemplate for exact replication
    voucher_template_pdf: Optional[str] = None
    # Path to pre-built .tmpl file (serialised VoucherTemplate)
    voucher_template_cache: Optional[str] = None

    # ── Persistence ──────────────────────────────────────────────────────────

    @classmethod
    def from_yaml(cls, yaml_path: str) -> 'SchoolProfile':
        with open(yaml_path, encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        data.setdefault('school_id', Path(yaml_path).parent.name)
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    def save(self, yaml_path: str):
        Path(yaml_path).parent.mkdir(parents=True, exist_ok=True)
        with open(yaml_path, 'w', encoding='utf-8') as f:
            yaml.dump(self.__dict__, f, default_flow_style=False, allow_unicode=True)

    # ── Factory helpers ───────────────────────────────────────────────────────

    @classmethod
    def from_settings(cls, settings) -> 'SchoolProfile':
        """Backward-compatible: build a profile from the existing .env settings."""
        return cls(
            school_id='default',
            name=settings.SCHOOL_NAME,
            address=settings.SCHOOL_ADDRESS,
            phone=settings.SCHOOL_PHONE,
            email=settings.SCHOOL_EMAIL,
            bank_name=settings.BANK_NAME,
            account_number=settings.ACCOUNT_NUMBER,
            account_title=settings.ACCOUNT_TITLE,
            license_key=settings.SCHOOL_LICENSE_KEY,
        )

    @classmethod
    def load_all(cls, schools_dir: str = 'schools') -> dict:
        """Return {school_id: SchoolProfile} for every school folder found."""
        profiles = {}
        base = Path(schools_dir)
        if base.exists():
            for folder in sorted(base.iterdir()):
                profile_file = folder / 'profile.yaml'
                if folder.is_dir() and profile_file.exists():
                    try:
                        p = cls.from_yaml(str(profile_file))
                        profiles[p.school_id] = p
                    except Exception:
                        pass
        return profiles

    # ── Helpers ───────────────────────────────────────────────────────────────

    @property
    def logo_exists(self) -> bool:
        return bool(self.logo_path) and Path(self.logo_path).exists()

    @property
    def profile_dir(self) -> Path:
        return Path('schools') / self.school_id

    def profile_yaml_path(self) -> str:
        return str(self.profile_dir / 'profile.yaml')
