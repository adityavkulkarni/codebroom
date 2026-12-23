# The benchmark corpus has its own tests/ folder full of deliberate dead code and
# imports of packages that aren't installed. Keep pytest from collecting it.
collect_ignore = ["corpus"]
