Developer Docs
==============

.. include:: ../partials/developer-docs.rst

The following diagram illustrates the role of Docker OpenWISP within the
OpenWISP architecture.

.. figure:: ../images/architecture-v2-docker-openwisp.png
    :target: ../../_images/architecture-v2-docker-openwisp.png
    :align: center
    :alt: OpenWISP Architecture: Docker OpenWISP

    **OpenWISP Architecture: highlighted Docker OpenWISP**

.. important::

    For an enhanced viewing experience, open the image above in a new
    browser tab.

    Refer to :doc:`/general/architecture` for more information.

.. contents:: **Table of Contents**:
    :depth: 2
    :local:

.. include:: ../partials/updating-host-file.rst

Building and Running Images
---------------------------

1. Install Docker.
2. In the root directory of the repository, run ``make develop``. Once the
   containers are ready, you can test them by accessing the domain names
   of the modules.

.. important::

    - The default username and password are ``admin``.
    - The default domains are ``dashboard.openwisp.org`` and
      ``api.openwisp.org``.
    - You will need to repeat step 2 each time you make changes and want
      to rebuild the images.
    - If you want to perform actions such as cleaning everything produced
      by ``docker-openwisp``, please refer to the :ref:`makefile options
      <docker_make_options>`.

Running Tests
-------------

The integration tests require the configured domains to resolve to
``localhost``. Follow the host file setup instructions above before running
them.

You can run tests using either ``geckodriver`` (Firefox) or
``chromedriver`` (Chromium).

**Chromium is preferred as it also checks for console log errors.**

Using Chromedriver
~~~~~~~~~~~~~~~~~~

Install WebDriver for Chromium for your browser version from
https://chromedriver.chromium.org/home and extract ``chromedriver`` to one
of directories from your ``$PATH`` (example: ``~/.local/bin/``).

Using Geckodriver
~~~~~~~~~~~~~~~~~

Install Geckodriver for Firefox for your browser version from
https://github.com/mozilla/geckodriver/releases and extract
``geckodriver`` to one of directories from your ``$PATH`` (example:
``~/.local/bin/``).

Finish Setup and Run Tests
~~~~~~~~~~~~~~~~~~~~~~~~~~

1. Install test requirements:

   .. code-block:: bash

       python3 -m pip install -r requirements-test.txt

2. (Optional) Modify configuration options in ``tests/config.json``:

   .. code-block:: yaml

       driver: Name of the driver to use for tests, "chromium" or "firefox"
       logs: Print container logs if an error occurs
       logs_file: Location of the log file for saving logs generated during tests
       headless: Run Selenium Chrome driver in headless mode
       load_init_data: Flag for running tests/data.py, only needs to be done once after database creation
       app_url: URL to reach the admin dashboard
       username: Username for logging into the admin dashboard
       password: Password for logging into the admin dashboard
       services_max_retries: Maximum number of retries to check if services are running
       services_delay_retries: Delay time (in seconds) for each retry when checking if services are running

3. Run tests with:

   .. code-block:: bash

       docker compose up -d
       ./runtests

   When finished, stop the containers with ``docker compose stop``.

4. To run a single test suite, use the following command:

   .. code-block:: bash

       ./runtests <TestSuite>.<TestCase>

The integration tests require a running Compose stack.

To run only the test-entry-point checks, use:

.. code-block:: bash

    ./runtests tests/test_ci_entrypoint.py

Run Quality Assurance Checks
----------------------------

We use `shfmt <https://github.com/mvdan/sh#shfmt>`__ to format shell
scripts, `hadolint <https://github.com/hadolint/hadolint#install>`__ to
lint Dockerfiles, and `prettier <https://prettier.io>`__ to check
formatting of YAML, JSON, CSS, JavaScript, and Markdown files.

To format all files, run:

.. code-block:: bash

    ./qa-format

To run quality assurance checks, use the ``run-qa-checks`` script:

.. code-block:: bash

    # Run QA checks before committing code
    ./run-qa-checks

.. _docker_make_options:

Makefile Options
----------------

Most commonly used:

- ``make start [IMAGE_REGISTRY=registry] [IMAGE_NAMESPACE=namespace]
  [OPENWISP_VERSION=version]``: Start OpenWISP containers on your server.
- ``make pull [IMAGE_REGISTRY=registry] [IMAGE_NAMESPACE=namespace]
  [OPENWISP_VERSION=version]``: Pull images from the registry.
- ``make stop``: Stop OpenWISP containers on your server.
- ``make develop``: Bundle all the commands required to build the images
  and run containers.
- ``make runtests``: Start containers and run test cases to ensure all
  services are working. It stops containers after the test suite passes.
- ``make clean``: Aggressively purge all containers, images, volumes, and
  networks related to ``docker-openwisp``.

Other options:

- ``make publish [IMAGE_REGISTRY=registry] [IMAGE_NAMESPACE=namespace]
  [OPENWISP_VERSION=version]``: Build, test, and publish images.
- ``make python-build``: Generate a random Django secret and set it in the
  ``.env`` file.
- ``make nfs-build``: Build the OpenWISP NFS server image.
- ``make base-build``: Build the OpenWISP base image. The base image is
  used in other OpenWISP images.
- ``make compose-build``: (default) Build OpenWISP images for development.
- ``make develop-runtests``: Similar to ``runtests``, but it doesn't stop
  the containers after running the tests, which may be desired for
  debugging and analyzing failing container logs.
- ``make develop-pythontests``: Similar to ``develop-runtests``, but it
  requires containers to be already running.
- ``make bump VERSION=x.y.z``: Bump the release version in
  ``images/common/openwisp/VERSION``. The ``Makefile`` reads
  ``RELEASE_VERSION`` from this file.
