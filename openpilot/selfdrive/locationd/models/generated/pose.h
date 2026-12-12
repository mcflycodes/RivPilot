#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_7709584353197367881);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4628944939154242342);
void pose_H_mod_fun(double *state, double *out_6637199455637433957);
void pose_f_fun(double *state, double dt, double *out_5305222961384819341);
void pose_F_fun(double *state, double dt, double *out_1807804338490394801);
void pose_h_4(double *state, double *unused, double *out_5058342271068388769);
void pose_H_4(double *state, double *unused, double *out_7391360457692146564);
void pose_h_10(double *state, double *unused, double *out_1525123481964624982);
void pose_H_10(double *state, double *unused, double *out_5132557100199982624);
void pose_h_13(double *state, double *unused, double *out_5525869093596762301);
void pose_H_13(double *state, double *unused, double *out_7843109790685072251);
void pose_h_14(double *state, double *unused, double *out_6240986280688665432);
void pose_H_14(double *state, double *unused, double *out_7092142759677920523);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}