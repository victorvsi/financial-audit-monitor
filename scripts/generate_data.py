"""Generate the synthetic source files."""

import argparse
from pathlib import Path

from audit_monitor.config import CONFIG_DIR, SOURCE_DIR, GeneratorSettings
from audit_monitor.generator import generate_dataset, write_dataset


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG_DIR / "generator.yaml")
    parser.add_argument("--output", type=Path, default=SOURCE_DIR)
    parser.add_argument("--seed", type=int, help="override the seed of the configuration file")
    args = parser.parse_args()

    settings = GeneratorSettings.from_yaml(args.config)
    if args.seed is not None:
        settings = settings.model_copy(update={"seed": args.seed})

    dataset = generate_dataset(settings)
    write_dataset(dataset, args.output)
    print(
        f"Seed {settings.seed}: {len(dataset.vendors)} vendors, {len(dataset.invoices)} invoices, "
        f"{len(dataset.payments)} payments and {len(dataset.expected_anomalies)} planted "
        f"anomalies written to {args.output}"
    )


if __name__ == "__main__":
    main()
