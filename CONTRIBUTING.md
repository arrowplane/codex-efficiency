# Contributing

Please include the behavior you expected, the CLI version, your Python and OS versions, and the smallest synthetic reproduction. Use fabricated session IDs, paths, tool arguments, and outputs. Keep real prompts, logs, and credentials local.

Run the suite from the source checkout with Python 3.9 or newer.

```sh
python3 -m unittest discover -s tests -v
```

For analyzer changes, exercise malformed or unsupported records and verify that emitted JSON contains only aggregate fields. For runner changes, exercise exit status, timeout, cancellation, and descendants in the same process group. Include platform-specific gaps in the review.

New runtime dependencies should solve a specific observed need. Keep pricing assumptions in research documentation, and record uncertainty when comparing workflow measurements. Contributions are intended for distribution under the project's MIT license.
