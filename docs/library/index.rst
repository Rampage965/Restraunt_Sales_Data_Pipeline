Library reference
=================

One page per module. Each starts with what the module does and why, followed by every
function, class and documented constant, generated from the docstrings. Private
helpers (``_name``) are included because this is documentation for people working on
the code; they are not a stable interface.

The app:

.. toctree::
   :maxdepth: 1

   pos_system
   server
   analytics
   competitors

Scripts (run from the project root as ``python scripts/<name>.py``):

.. toctree::
   :maxdepth: 1

   build_site
   seed_data
   set_password
   backup_db
