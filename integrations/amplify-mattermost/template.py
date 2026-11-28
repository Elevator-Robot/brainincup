"""Build a self-contained CloudFormation template; this command never calls AWS."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit


def validate(config):
    origin = urlsplit(config["mattermost_origin"])
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password
            or origin.path not in {"", "/"} or origin.query or origin.fragment):
        raise ValueError("mattermost_origin must be an HTTPS origin")
    apps = config["apps"]
    if not 1 <= len(apps) <= 10:
        raise ValueError("Configure between one and ten apps per stack")
    ids = set()
    for app in apps:
        if not re.fullmatch(r"[a-z0-9]{1,20}", app["id"]) or app["id"] in ids:
            raise ValueError("App IDs must be unique Amplify IDs")
        ids.add(app["id"])
        if not isinstance(app["label"], str) or not 1 <= len(app["label"]) <= 100:
            raise ValueError("Each app needs a label of at most 100 characters")
        if not isinstance(app["branches"], list) or not app["branches"] or not all(
                isinstance(branch, str) and 0 < len(branch) <= 255 for branch in app["branches"]):
            raise ValueError("Each app needs branch names or glob patterns")
        for branch, url in app.get("sites", {}).items():
            if not isinstance(branch, str) or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::443)?/?", url):
                raise ValueError("App site URLs must be HTTPS origins")
    if len(json.dumps(apps)) > 1800:
        raise ValueError("App routes exceed the Lambda environment budget; use another stack")


def build(config):
    validate(config)
    app_arns = [{"Fn::Sub": f"arn:${{AWS::Partition}}:amplify:us-east-1:${{AWS::AccountId}}:apps/{app['id']}"} for app in config["apps"]]
    branch_arns = [{"Fn::Sub": arn["Fn::Sub"] + "/branches/*"} for arn in app_arns]
    job_arns = [{"Fn::Sub": arn["Fn::Sub"] + "/branches/*/jobs/*"} for arn in app_arns]
    resources = {}
    secret_refs, route_parts = [], ["{"]
    for index, app in enumerate(config["apps"]):
        logical_id = "WebhookSecret" + app["id"]
        resources[logical_id] = {
            "Type": "AWS::SecretsManager::Secret",
            "DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain",
            "Properties": {"Description": f"Mattermost incoming webhook for Amplify app {app['id']}"},
        }
        secret_refs.append({"Ref": logical_id})
        # Join only the ARN into JSON. Labels/globs remain literal strings, not
        # CloudFormation substitution syntax, and webhook values never enter it.
        route = {key: app[key] for key in ["label", "branches", "sites"] if key in app}
        route_parts += [("," if index else "") + json.dumps(app["id"]) + ":"
                        + json.dumps(route)[:-1] + ',"webhook_secret_arn":"',
                        {"Ref": logical_id}, '"}']
    route_parts += ["}"]
    get_arn = lambda name: {"Fn::GetAtt": [name, "Arn"]}
    enabled = {"Fn::If": ["NotificationsEnabled", "ENABLED", "DISABLED"]}
    resources.update({
        "DeliveryTable": {
            "Type": "AWS::DynamoDB::Table",
            "Properties": {
                "BillingMode": "PAY_PER_REQUEST",
                "AttributeDefinitions": [{"AttributeName": "deployment", "AttributeType": "S"}],
                "KeySchema": [{"AttributeName": "deployment", "KeyType": "HASH"}],
                "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True},
                "SSESpecification": {"SSEEnabled": True},
            },
        },
        "FailureQueue": {
            "Type": "AWS::SQS::Queue",
            "Properties": {"MessageRetentionPeriod": 1209600, "SqsManagedSseEnabled": True},
        },
        "ReporterLogGroup": {
            "Type": "AWS::Logs::LogGroup",
            "Properties": {"LogGroupName": {"Fn::Sub": "/aws/lambda/${AWS::StackName}-reporter"},
                           "RetentionInDays": 14},
        },
        "ReporterRole": {
            "Type": "AWS::IAM::Role",
            "Properties": {
                "AssumeRolePolicyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"},
                                   "Action": "sts:AssumeRole"}],
                },
                "Policies": [{
                    "PolicyName": "ReportConfiguredAmplifyApps",
                    "PolicyDocument": {"Version": "2012-10-17", "Statement": [
                        {"Effect": "Allow", "Action": "amplify:GetApp", "Resource": app_arns},
                        # ListBranches authorizes the app's /branches/* collection at runtime.
                        {"Effect": "Allow", "Action": ["amplify:GetBranch", "amplify:ListBranches", "amplify:ListJobs"], "Resource": branch_arns},
                        {"Effect": "Allow", "Action": "amplify:GetJob", "Resource": job_arns},
                        {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": secret_refs},
                        {"Effect": "Allow", "Action": "dynamodb:UpdateItem", "Resource": get_arn("DeliveryTable")},
                        {"Effect": "Allow", "Action": "sqs:SendMessage", "Resource": get_arn("FailureQueue")},
                        {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                         "Resource": {"Fn::GetAtt": ["ReporterLogGroup", "Arn"]}},
                    ]},
                }],
            },
        },
        "Reporter": {
            "Type": "AWS::Lambda::Function", "DependsOn": "ReporterLogGroup",
            "Properties": {
                "FunctionName": {"Fn::Sub": "${AWS::StackName}-reporter"},
                "Description": "Detailed multi-app Amplify deployment reports in Mattermost",
                "Runtime": "python3.12", "Handler": "index.handler",
                "Architectures": ["arm64"], "MemorySize": 256, "Timeout": 120,
                "Role": get_arn("ReporterRole"),
                "Code": {"ZipFile": Path(__file__).with_name("reporter.py").read_text()},
                "Environment": {"Variables": {
                    "APP_ROUTES": {"Fn::Join": ["", route_parts]},
                    "ACCOUNT_ID": {"Ref": "AWS::AccountId"},
                    "DELIVERY_TABLE": {"Ref": "DeliveryTable"},
                    "MATTERMOST_ORIGIN": config["mattermost_origin"].rstrip("/"),
                }},
                "DeadLetterConfig": {"TargetArn": get_arn("FailureQueue")},
            },
        },
        "AsyncRetries": {
            "Type": "AWS::Lambda::EventInvokeConfig",
            "Properties": {"FunctionName": {"Ref": "Reporter"}, "Qualifier": "$LATEST",
                           "MaximumEventAgeInSeconds": 3600, "MaximumRetryAttempts": 2},
        },
        "DeploymentEvents": {
            "Type": "AWS::Events::Rule",
            "Properties": {
                "Description": "Amplify deployment changes for explicitly registered apps",
                "State": enabled,
                "EventPattern": {"source": ["aws.amplify"],
                                 "detail-type": ["Amplify Deployment Status Change"],
                                 "region": ["us-east-1"], "account": [{"Ref": "AWS::AccountId"}],
                                 "detail": {"appId": [app["id"] for app in config["apps"]]}},
                "Targets": [{"Id": "ReportDeployment", "Arn": get_arn("Reporter"),
                             "DeadLetterConfig": {"Arn": get_arn("FailureQueue")},
                             "RetryPolicy": {"MaximumEventAgeInSeconds": 3600, "MaximumRetryAttempts": 185}}],
            },
        },
        "Reconciliation": {
            "Type": "AWS::Events::Rule",
            "Properties": {
                "Description": "Recover missed events and refresh deployment steps every five minutes",
                "State": enabled, "ScheduleExpression": "rate(5 minutes)",
                "Targets": [{"Id": "ReconcileDeployments", "Arn": get_arn("Reporter"),
                             "DeadLetterConfig": {"Arn": get_arn("FailureQueue")},
                             "RetryPolicy": {"MaximumEventAgeInSeconds": 3600, "MaximumRetryAttempts": 185}}],
            },
        },
        "FailureQueuePolicy": {
            "Type": "AWS::SQS::QueuePolicy",
            "Properties": {
                "Queues": [{"Ref": "FailureQueue"}],
                "PolicyDocument": {"Version": "2012-10-17", "Statement": [{
                    "Effect": "Allow", "Principal": {"Service": "events.amazonaws.com"},
                    "Action": "sqs:SendMessage", "Resource": get_arn("FailureQueue"),
                    "Condition": {"ArnEquals": {"aws:SourceArn": [get_arn("DeploymentEvents"), get_arn("Reconciliation")]}},
                }]},
            },
        },
    })
    for rule in ["DeploymentEvents", "Reconciliation"]:
        resources[rule + "Permission"] = {
            "Type": "AWS::Lambda::Permission",
            "Properties": {"Action": "lambda:InvokeFunction", "FunctionName": {"Ref": "Reporter"},
                           "Principal": "events.amazonaws.com", "SourceArn": get_arn(rule),
                           "SourceAccount": {"Ref": "AWS::AccountId"}},
        }
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Multi-app Amplify deployment reporting through Mattermost incoming webhooks",
        "Parameters": {"Enabled": {"Type": "String", "AllowedValues": ["true", "false"], "Default": "false"}},
        "Conditions": {"NotificationsEnabled": {"Fn::Equals": [{"Ref": "Enabled"}, "true"]}},
        "Resources": resources,
        "Outputs": {
            "ReporterFunction": {"Value": {"Ref": "Reporter"}},
            "DeadLetterQueue": {"Value": {"Ref": "FailureQueue"}},
            **{"WebhookSecret" + app["id"]: {"Description": f"Set the webhook URL for {app['id']} before enabling.",
                                           "Value": {"Ref": "WebhookSecret" + app["id"]}}
               for app in config["apps"]},
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(json.loads(args.config.read_text())), indent=2))
