#!/bin/sh
# Simulate a host hook failing after Git has written the checkout.
if [ "$TEST_REMOVE_ENV" = true ]; then
	rm -f .env
fi
exit 1
