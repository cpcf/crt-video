# Build the two helper libraries the renderer loads with ctypes.
#   make            build filter.so and blend.so here
#   sudo make install   copy the renderer to /usr/local/libexec/crt-576i
CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra
DEST ?= /usr/local/libexec/crt-576i

all: filter.so blend.so

filter.so: filter-576i.c
	$(CC) $(CFLAGS) -shared -fPIC -o $@ $<

blend.so: blend-576i.c
	$(CC) $(CFLAGS) -shared -fPIC -o $@ $<

install: all
	install -d -m 0755 $(DEST)
	install -m 0755 start-576i $(DEST)/start
	install -m 0644 mirror-576i.py $(DEST)/mirror.py
	install -m 0644 film_source.py idle_slideshow.py filter.so blend.so $(DEST)/

clean:
	rm -f filter.so blend.so

.PHONY: all install clean
