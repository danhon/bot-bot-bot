# Starfleet Posting labels

The [approved Posting catalog](../labeler/starter-posting-policy.json)
contains 47 duty stations drawn from Starfleet Jobs vacancies. It keeps
ships first and alphabetizes both groups. Names preserve the generated
station spelling and registry, while codes start with `sf-posting-`.

## Account assignments

The private Job and Posting endpoints update separate slots for the
same account DID. The labeler reads the newest signed event in the
requested slot, then atomically negates the former value and grants
the replacement. Existing SQLite history and replay cursors remain in
place.

The pilot uses `posting <posting-code>` and `posting remove` to manage a
duty station. The Job commands and socket path remain compatible with
the original pilot. The separate Posting socket path also lets an older
labeler reject a Posting request before it reaches the Job writer.
