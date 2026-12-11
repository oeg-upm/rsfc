import os
import json
import sys
import click

@click.command(help="RSFC - EVERSE Research Software Fairness Checks")
@click.option('--repo', help="URL of the Github/Gitlab repository to be analyzed, or a Zenodo DOI/record URL (10.5281/zenodo.X, https://doi.org/10.5281/zenodo.X, https://zenodo.org/records/X) whose linked repository will be analyzed")
@click.option('--local', type=click.Path(exists=True, file_okay=False), help="Local path of the repository to be analyzed")
@click.option('-b', help="Name of the repo branch to analyze. By default main/master")
@click.option('-v', help="Tag of the release to analyze. By default latest release.")
@click.option('--ftr', is_flag=True, help="Flag to indicate if JSON-LD in FTR format is desired")
@click.option('--id', help="Identifier of a specific test. Only that test will be ran")
@click.option('--metadata', type=click.Path(exists=True, dir_okay=False), help="SOMEF metadata file in case you already have one")
@click.option('-t', help="Authorization Github token")
@click.option('-s', is_flag=True, help="Flag to indicate if SOMEFs output is to be saved locally")
def main(repo, local, b, v, ftr, id, metadata, t, s):

    if local:
        if repo:
            raise click.UsageError("You can't use '--repo' and '--local' at the same time.")
        if b or v or t:
            raise click.UsageError("Remote options ('-b', '-v', '-t') cannot be used with '--local'.")
            
    if not repo and not local:
        raise click.UsageError("Either '--repo' or '--local' must be passed.")

    if b and v:
        raise click.UsageError("You can't use '-b' and '-v' at the same time.")

    if id is not None:
        from rsfc.utils.registry import test_registry
        import rsfc.rsfc_checks  # noqa: F401  (registers the checks)
        if test_registry.get_test(id) is None:
            raise click.UsageError(
                f"Unknown test id '{id}'. Valid ids: {', '.join(test_registry.get_test_ids())}"
            )
        if local:
            from rsfc.utils.constants import LOCAL_EXEC_TESTS
            if id not in LOCAL_EXEC_TESTS:
                raise click.UsageError(
                    f"Test '{id}' is only available for remote repositories ('--repo')."
                )

    click.echo("Making preparations...")
    
    from rsfc.rsfc_core import start_assessment
    from rsfc.utils.rsfc_helpers import resolve_w3id, remove_git_from_url, is_valid_repo_url, is_zenodo_url
    from rsfc.utils.exceptions import GithubRateLimitExceeded, RSFCError, ZenodoRecordError
    from rsfc.harvesters.zenodo_harvester import ZenodoHarvester
    
    doi_url = None
    if repo:
        click.echo("Checking if url is w3id")
        target = resolve_w3id(repo)
        if target is None:
            click.echo(click.style(
                f"\nERROR: Could not resolve w3id '{repo}'. Check the URL and your connection.",
                fg="red"), err=True)
            sys.exit(1)

        if is_zenodo_url(target):
            # Zenodo DOI or record: analyze the repository linked in the record
            click.echo("Retrieving Zenodo record")
            try:
                record = ZenodoHarvester(target)
            except ZenodoRecordError as e:
                click.echo(click.style(f"\nERROR: {e}", fg="red"), err=True)
                sys.exit(1)
            target = record.repository_url
            doi_url = record.doi_url
            # Same as SOMEF: analyze the release in the record unless -b or -v is given
            if not b and not v:
                v = record.tag
            click.echo(f"Zenodo record points to {target}" + (f" (tag {v})" if v else ""))
        else:
            target = remove_git_from_url(target)
            if not is_valid_repo_url(target):
                raise click.UsageError(
                    "'--repo' must be a repository URL such as https://github.com/owner/repo "
                    f"or a Zenodo DOI such as 10.5281/zenodo.X (got '{target}')."
                )
        mode = "remote"
    else:
        target = local
        mode = "local"
    
    try:
        rsfc_asmt, table = start_assessment(target, b, v, ftr, id, metadata, t, s, mode, doi_url)
        
    except GithubRateLimitExceeded as e:
        click.echo(click.style(f"\nERROR: {e}", fg="red"), err=True)
        click.echo("If you want to keep using RSFC, please use a Github token. More information available in this project's README file.")
        sys.exit(1)
    except RSFCError as e:
        click.echo(click.style(f"\nERROR: {e}", fg="red"), err=True)
        sys.exit(1)
    
    output_dir = './rsfc_output/'
    output_file = "rsfc_assessment.json"
    output_path = os.path.join(output_dir, output_file)
    
    click.echo("Saving assessment locally...")
    os.makedirs(output_dir, exist_ok=True)

    if os.path.exists(output_path):
        os.remove(output_path)

    with open(output_path, 'w') as f:
        json.dump(rsfc_asmt, f, indent=4)
        
    click.echo("Creating terminal output...")
    click.echo(table)

if __name__ == "__main__":
    main()