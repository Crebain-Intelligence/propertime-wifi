.PHONY: bootstrap test lint check build package clean

bootstrap:
	./manage bootstrap

test:
	PYTHONPATH=. ./.venv/bin/python -m unittest discover -s tests -v

lint:
	./.venv/bin/python -m compileall -q propertime_wifi tests
	plutil -lint mac_app/Info.plist
	zsh -n manage mac_app/build-app.sh scripts/package-release.sh

check: test lint

build:
	./mac_app/build-app.sh

package: check build
	./scripts/package-release.sh

clean:
	rm -rf build dist

