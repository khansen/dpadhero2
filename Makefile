# Host-side tests for the XM button chart converter. No NES toolchain needed.
.PHONY: test sanitize

test:
	mkdir -p build
	$(CC) -std=c11 -g -Wall -Werror -O2 $(CFLAGS) tools/xm2btn/*.c -o build/xm2btn
	python3 tests/test_xm2btn.py

sanitize:
	$(MAKE) test CFLAGS="-fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer"
