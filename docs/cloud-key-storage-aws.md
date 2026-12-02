# Optional: Keep the Signing Key in AWS S3

The template needs no cloud account. By default the secure boot signing key's master copy lives in a password
manager or encrypted offline storage, and CI reads it from the `SECURE_BOOT_SIGNING_KEY` GitHub secret (see
[release_process.md](release_process.md), "Signing Key Management").

Follow this guide only if your team wants the master copy in an AWS S3 bucket instead, for example so several
people can fetch it with their own logins and every access is logged. Everything here is off until you turn it
on.

## What the Opt-In Adds

| Piece                       | Where                                                       | Default |
| --------------------------- | ----------------------------------------------------------- | ------- |
| AWS CLI v2                  | Dev container, `INSTALL_AWS` build argument in `Dockerfile` | Off     |
| `boto3` (AWS Python SDK)    | Dev container, `.devcontainer/requirements-aws.txt`         | Off     |
| Your AWS login in container | `~/.aws` mount line in `.devcontainer/devcontainer.json`    | Off     |

CI does not change: it always reads the key from the GitHub secret, never from S3.

## 1. Turn It On

1. In `.devcontainer/devcontainer.json`, set the build argument to `"true"`:

    ```jsonc
    "build": {
      "dockerfile": "./Dockerfile",
      "args": {
        "INSTALL_AWS": "true"
      }
    },
    ```

2. On the host (not in the container), make sure the AWS config folder exists. The mount fails if it does not:

    ```bash
    mkdir -p ~/.aws
    ```

3. In the same file, uncomment the `~/.aws` line under `mounts`, so your login survives container rebuilds:

    ```jsonc
    "source=${localEnv:HOME}/.aws,target=/home/ubuntu/.aws,type=bind",
    ```

4. Rebuild the container. In VS Code: Command Palette, "Dev Containers: Rebuild Container".

5. Check that the tools are there, in a container terminal:

    ```bash
    aws --version
    python -c "import boto3; print(boto3.__version__)"
    ```

Any value other than `true` or `false` stops the container build with an error, so a typo cannot silently turn
it off.

## 2. Log In

### Recommended: IAM Identity Center (single sign-on)

Your AWS administrator gives you a start URL (like `https://<your-org>.awsapps.com/start`), the region where
Identity Center runs, and a permission set for the signing key (see step 4). Then, once:

```bash
aws configure sso --use-device-code
```

It asks for:

| Prompt                  | Answer                                                   |
| ----------------------- | -------------------------------------------------------- |
| SSO session name        | Any short name, e.g. `company`                           |
| SSO start URL           | The start URL from your administrator                    |
| SSO region              | The Identity Center region, e.g. `eu-central-1`          |
| SSO registration scopes | Press Enter for the default                              |
| Account and role        | Pick the account and the signing-key permission set      |
| Default client Region   | The bucket's region                                      |
| CLI default output      | Press Enter for the default                              |
| Profile name            | Any short name, e.g. `firmware-keys`                     |

`--use-device-code` prints a URL and a code. Open the URL in any browser, enter the code and approve. This works
inside the container, where no browser runs.

The login expires after a few hours (your administrator sets how long). Log in again with:

```bash
aws sso login --profile firmware-keys --use-device-code
```

Use the profile in every command below, or set it once per terminal:

```bash
export AWS_PROFILE=firmware-keys
```

### Fallback: access keys

Only if your organisation has no Identity Center. Create an IAM user with the read or write policy from step 4,
create an access key for it, then:

```bash
aws configure --profile firmware-keys
```

Access keys do not expire on their own. Keep them out of the repository, rotate them regularly, and if one leaks,
deactivate it in the IAM console right away (deleting it from a file or from git history is not enough).

### Check the login

```bash
aws sts get-caller-identity
```

It prints your account ID and role or user. If it fails, the commands below will fail too.

## 3. Create the Bucket (Once, by the Key Owner)

Pick a bucket name (globally unique, lowercase) and the region:

```bash
BUCKET=<company>-firmware-keys
REGION=eu-central-1

# Create the bucket. In us-east-1, leave out --create-bucket-configuration.
aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
    --create-bucket-configuration LocationConstraint="$REGION"

# No public access, ever
aws s3api put-public-access-block --bucket "$BUCKET" \
    --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

# Keep every earlier version of the key, so an overwrite can be undone
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled

# Encrypt everything stored in the bucket
aws s3api put-bucket-encryption --bucket "$BUCKET" --server-side-encryption-configuration \
    '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
```

Check the result:

```bash
aws s3api get-public-access-block --bucket "$BUCKET"
aws s3api get-bucket-versioning --bucket "$BUCKET"
aws s3api get-bucket-encryption --bucket "$BUCKET"
```

Use this bucket for signing keys only, so the access rights below stay simple.

## 4. Access Rights

Give each person only what they need. Replace `<bucket>` in both policies and attach them to a permission set
in IAM Identity Center (or to an IAM group, with access keys).

**Release builders** can download the key, nothing else:

```json
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "ReadSigningKey",
            "Effect": "Allow",
            "Action": "s3:GetObject",
            "Resource": "arn:aws:s3:::<bucket>/keys/*"
        }
    ]
}
```

**The key owner** can also upload, list and restore earlier versions:

```json
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "ManageSigningKey",
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"],
            "Resource": "arn:aws:s3:::<bucket>/keys/*"
        },
        {
            "Sid": "ListSigningKeys",
            "Effect": "Allow",
            "Action": ["s3:ListBucket", "s3:ListBucketVersions"],
            "Resource": "arn:aws:s3:::<bucket>",
            "Condition": { "StringLike": { "s3:prefix": ["keys/*", "keys/"] } }
        }
    ]
}
```

Nobody needs `s3:DeleteObject` for daily work. Keep deletes with the AWS account administrator.

## 5. Store a New Key

Generate the key as described in [release_process.md](release_process.md), "Generating a New Key", then upload
it and update the CI copy:

```bash
aws s3 cp keys/secure_boot_signing_key.pem \
    "s3://$BUCKET/keys/secure_boot_signing_key.pem" --sse AES256

# Check it is there
aws s3 ls "s3://$BUCKET/keys/"

# CI copy: paste the output into GitHub, Settings, Secrets, SECURE_BOOT_SIGNING_KEY
base64 -w 0 keys/secure_boot_signing_key.pem
```

## 6. Download the Key for a Local Release Build

```bash
aws s3 cp "s3://$BUCKET/keys/secure_boot_signing_key.pem" keys/secure_boot_signing_key.pem
chmod 600 keys/secure_boot_signing_key.pem

./scripts/build_release.sh --type release
```

`keys/` is gitignored. Delete the local copy when you no longer need it:

```bash
rm keys/secure_boot_signing_key.pem
```

## 7. Replace or Restore the Key

Replacing the signing key is a device decision first. A device with secure boot only trusts the key digests
burned into its eFuses, so firmware signed with a new key will not boot on devices provisioned with the old one.
Decide how devices move to the new key (ESP-IDF Secure Boot V2 documentation, "Key Revocation") before you
upload anything.

When the team has decided, upload the new key with the step 5 commands. Versioning keeps the old one. Update the
GitHub secret and tell every release builder to download the key again.

To get an earlier version back:

```bash
aws s3api list-object-versions --bucket "$BUCKET" --prefix keys/secure_boot_signing_key.pem
aws s3api get-object --bucket "$BUCKET" --key keys/secure_boot_signing_key.pem \
    --version-id <VersionId from the list> keys/secure_boot_signing_key.pem
```

## Where the Key Lives with This Opt-In

| Location                                        | Purpose                                    |
| ----------------------------------------------- | ------------------------------------------ |
| **S3** (`s3://<bucket>/keys/`)                  | Master copy, versioned, never deleted      |
| **GitHub Secret** (`SECURE_BOOT_SIGNING_KEY`)   | Base64 copy for CI                         |
| **Local** (`keys/secure_boot_signing_key.pem`)  | Downloaded for one release build, ignored  |

## Turn It Off Again

Set `"INSTALL_AWS": "false"`, comment out the `~/.aws` mount line and rebuild the container. Move the master
copy back to your password manager or offline storage first, if S3 held it.
