Quick Start Guide
=================

This page explains how to deploy OpenWISP using the docker images provided
by Docker OpenWISP.

.. contents:: **Table of Contents**:
    :depth: 1
    :local:

Available Images
----------------

The images are hosted on `Docker Hub
<https://hub.docker.com/u/openwisp>`__ and `GitLab Container Registry
<https://gitlab.com/openwisp/docker-openwisp/container_registry>`__.
Docker Hub is the default image source used by the deployment.

Image Tags
~~~~~~~~~~

All images are tagged using the following convention:

====== =========================================================
Tag    Software Version
====== =========================================================
latest This is the most recent official release of OpenWISP.

       On Github, this corresponds to the latest tagged release.
edge   This is the development version of OpenWISP.

       On Github, this corresponds to the current master branch.
====== =========================================================

Auto Install Script
-------------------

.. figure:: ../images/auto-install.png
    :target: ../../_images/auto-install.png
    :alt: Auto Install Script for Docker OpenWISP

The `auto-install
<https://github.com/openwisp/docker-openwisp/blob/master/deploy/auto-install.sh>`_
script can be used to quickly install an OpenWISP instance on your server.

.. note::

    The auto-install script supports Debian 11, 12 and 13, and Ubuntu
    22.04, 24.04 and 26.04.

    On other distributions, install the required dependencies for your
    system and deploy using `Docker Compose <using docker compose_>`_ or
    another container deployment method. Use the `auto-install script's
    source
    <https://github.com/openwisp/docker-openwisp/blob/master/deploy/auto-install.sh>`_
    as a reference for the required setup.

It will install the required system dependencies and start the docker
containers.

This script prompts the user for basic configuration parameters required
to set up OpenWISP. Below are the prompts and their descriptions:

- **OpenWISP Version:** Version of OpenWISP you want to install. If you
  leave this blank, the latest released version will be installed. The
  selected version takes precedence over ``OPENWISP_VERSION`` in a
  supplied ``.env`` file or the existing configuration during an upgrade.
- **.env File Path:** Path to an existing :doc:`".env" file <settings>`
  file if you have one. If you leave this blank, the script will continue
  prompting for additional configuration.
- **Domains:** The fully qualified domain names for the :ref:`Dashboard
  <dashboard_domain>`, :ref:`API <api_domain>`, and :ref:`OpenVPN
  <vpn_domain>` services.
- **Site Manager Email:** Email address of the site manager. This email
  address will serve as the default sender address for all email
  communications from OpenWISP.
- **Let's Encrypt Email:** Email address for Let's Encrypt to use for
  certificate generation. If you leave this blank, a self-signed
  certificate will be generated.

.. include:: ../partials/updating-host-file.rst

Run the following commands to download the `auto-install
<https://github.com/openwisp/docker-openwisp/blob/master/deploy/auto-install.sh>`_
script and execute it:

.. code-block:: bash

    curl https://raw.githubusercontent.com/openwisp/docker-openwisp/master/deploy/auto-install.sh -o auto-install.sh
    sudo bash auto-install.sh

The default installation path is ``/opt/openwisp``. To install to a
different directory, pass it to the ``--install`` option:

.. code-block:: bash

    sudo bash auto-install.sh --install /srv/openwisp

For unattended installations, supply a version and an existing
configuration file:

.. code-block:: bash

    sudo bash auto-install.sh --non-interactive --version edge --env-file ./production.env

Replace ``edge`` with a release tag to deploy a specific release. The
supplied file must contain your deployment settings and credentials. The
installer preserves those settings, sets ``OPENWISP_VERSION`` to the
selected version, and sets ``DEV_MODE=False``.

``--non-interactive`` requires both ``--version`` and ``--env-file`` for
installation. Missing values or unreadable files cause an error before
system setup begins. Unsupported operating systems are rejected without
asking for confirmation. Git terminal credential prompts are disabled in
this mode. The unattended completion message does not print database
credentials; these remain in the installed ``.env`` file. Package
installation keeps locally modified system configuration files in
unattended mode. Without ``--non-interactive``, omitted options are
prompted for as usual; piped answers remain supported. Prompted version
and configuration path answers have surrounding spaces/tabs and trailing
CRLF whitespace removed; command-line values are taken literally. The
supplied configuration must not be the installer log (including a link to
it).

Installation and upgrade both check the requested branch or tag before
replacing an existing checkout.

The auto-install script maintains a log, which is useful for debugging or
checking the real-time output of the script. You can view the log by
running the following command:

.. code-block:: bash

    tail -n 50 -f /opt/openwisp/autoinstall.log

The auto-install script can be used to upgrade installations that were
originally deployed using this script. You can upgrade your installation
by using the following command

.. code-block:: bash

    sudo bash auto-install.sh --upgrade

To upgrade an installation in a custom directory, pass its path to the
``--upgrade`` option:

.. code-block:: bash

    sudo bash auto-install.sh --upgrade /srv/openwisp

For an unattended upgrade, provide the version and keep the existing
settings:

.. code-block:: bash

    sudo bash auto-install.sh --upgrade /srv/openwisp --non-interactive --version edge

``--env-file`` is not accepted with ``--upgrade`` because upgrades restore
the existing installation's configuration. The selected Git branch or
release tag is checked before replacing the checkout. If this check fails,
the checkout and its configuration backup are left unchanged.

The download completes in a temporary directory before the existing
checkout or ``backup.env`` is replaced. If cloning or checkout fails, the
existing files are kept unchanged. Fix the download issue and retry with
the same installation directory. After a successful download, the existing
configuration is saved to ``backup.env.pending`` and ``backup.env`` and
restored during the upgrade. The pending copy is kept until startup
succeeds. If an upgrade stops while restoring settings or starting
services, retrying uses that original copy instead of the partially
restored ``.env``. Do not edit or remove either backup while recovering an
interrupted upgrade. After success, the pending copy is removed and
``backup.env`` remains.

A non-empty destination without ``.env`` or a pending recovery backup is
not removed automatically; inspect it before retrying. A supplied settings
file is staged at ``config.env`` until installation succeeds; an existing
directory at that path is rejected without changing it.

The upgrade requires Docker Compose 2.33.1 or later. If Compose is missing
or older, the script stops before replacing the existing installation.
Upgrade the Docker Compose plugin, then run the upgrade command again.

.. warning::

    Upgrades briefly interrupt all services while the auto-install script
    recreates containers and networks to apply configuration changes.
    OpenWISP images and any missing dependency images are downloaded
    before services stop to minimize downtime. If a download fails,
    services are left running. Persistent data volumes are preserved.

.. note::

    - If you're having any installation issues with the ``latest``
      version, you can try auto-installation with the ``edge`` version,
      which ships the development version of OpenWISP.
    - Still facing errors while installation? Please :doc:`read the FAQ
      <faq>`.

Using Docker Compose
--------------------

This setup is suitable for single-server setup requirements. It is quicker
and requires less prior knowledge about OpenWISP & networking.

The Compose deployment requires Docker Engine 28 or later and Docker
Compose 2.33.1 or later. To enable IPv6 on the ingress network, set
``INGRESS_IPV6_ENABLED=true`` in ``.env`` before starting the deployment.
Public IPv6 access also requires a host IPv6 address and firewall rules
for the published ports. Hostname-based access requires DNS AAAA records.

1. Install requirements:

   .. code-block:: bash

       sudo apt -y update
       sudo apt -y install git docker.io make
       # Please ensure docker is installed properly and the following
       # command show system information. In most machines, you'll need to
       # add your user to the `docker` group and re-login to the shell.
       docker info

2. Setup repository:

   .. code-block:: bash

       git clone https://github.com/openwisp/docker-openwisp.git
       cd docker-openwisp

   To use a release other than ``edge``, set ``OPENWISP_VERSION`` in
   ``.env`` to ``latest`` or a specific release version, for example:

   .. code-block:: bash

       OPENWISP_VERSION=25.10.4

   This configuration is used for image pulling and by Docker Compose, and
   it persists across subsequent ``make start`` commands.

3. Configure:

   Please refer to the :doc:`settings` and :doc:`customization` pages to
   configure any aspect of your OpenWISP instance.

   This repository defaults to development mode. Before production
   deployment, set ``DEV_MODE=False`` in ``.env``. The ``make start``
   command refuses to run while development mode is enabled.

   For production deployments, make sure to change the values for
   :ref:`essential <docker_essential_env>` and :ref:`security
   <docker_security_env>` variables.

4. Deploy:

   Use the ``make start`` command to pull images and start the containers.

   .. note::

       If you want to shutdown services for maintenance or any other
       purposes, please use ``make stop``.

If you are facing errors during the installation process, :doc:`read the
FAQ <faq>` for known issues.
