# Samples

Synthetic files for tests and demos. Every name, member ID, NPI, payer and bank number is fictitious.

- `837p_sample.x12`: one interchange, four professional claims for two subscribers
- `835_sample.x12`: remittance covering three of those claims (paid, denied for missing authorization, partially denied for bundling); the fourth is still outstanding
- `adt_registrations.hl7`: two ADT^A04 registrations whose MRNs link to the claims through REF*EA

Regenerate with `python samples/generate_samples.py`. The generator computes ISA padding and SE/GE/IEA counts.
