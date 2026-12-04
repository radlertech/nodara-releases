# Public release keys

`primary.pub.pem` and `backup.pub.pem` belong here: RSA public keys of at least 3072 bits, the
same ones built into the Nodara installers and updater.

**Only public keys.** A file that contains `PRIVATE KEY` must never be committed anywhere.
Signing stops until both files are present.
