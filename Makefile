.PHONY: validate test index report

validate:
	python3 scripts/validate_repo.py

test:
	python3 -m unittest discover -s tests -v

index:
	python3 scripts/build_index.py

report:
	python3 scripts/weekly_report.py --no-publish
