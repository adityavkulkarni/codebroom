# The benchmark corpora have their own tests/ folders full of deliberate dead code and
# imports of packages that aren't installed. Keep pytest from collecting them.
collect_ignore = ["corpus", "holdout"]
