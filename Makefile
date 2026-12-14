.PHONY: bootstrap test lint check build package signed-release clean

bootstrap:
	./manage bootstrap

test:
	PYTHONPATH=. ./.venv/bin/python -m unittest discover -s tests -v
	mkdir -p build
	xcrun swiftc mac_app/AssignmentSelection.swift tests/AssignmentSelectionTests.swift -o build/test-assignment-selection
	./build/test-assignment-selection

lint:
	./.venv/bin/python -m compileall -q propertime_wifi tests
	plutil -lint mac_app/Info.plist
	for script in manage mac_app/build-app.sh scripts/*.sh; do zsh -n "$$script" || exit 1; done

check: test lint

build:
	./mac_app/build-app.sh

package: check build
	./scripts/package-release.sh

signed-release: package
	./scripts/sign-release.sh

clean:
	rm -rf build dist

